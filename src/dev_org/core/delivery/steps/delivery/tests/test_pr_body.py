"""The PR body's evidence lines and the one outcome record (GIT-R14/R15/R19).

Under each criterion stands one evidence line, and a box is ticked only
when that line starts ``Checked:``. The status line, the ticks, the draft
flag, the labels and the last line all come from the single
``AttemptOutcome`` record, so they cannot disagree; every end of an
attempt leaves GitHub in exactly one of the states of GIT-R19.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin, PrFacts
from dev_org.core.merge.drafts import draft_body
from dev_org.core.merge.drafts.draft_promote import require_ready
from dev_org.model.board.lifecycle import (
    LABEL_NEEDS_HUMAN,
    LABEL_NEEDS_SPLIT,
    LABEL_PARTIAL,
    OUTCOME_COMPLETE,
    AttemptOutcome,
    CriterionEvidence,
    attempt_outcome,
    criterion_evidence,
)
from dev_org.model.results.verdicts import CriterionVerdict, VerdictKind, tick_criteria_in_body

if TYPE_CHECKING:
    from collections.abc import Mapping

ROOT = pathlib.Path(__file__).resolve().parents[7]
NAMED = "tests/test_cart.py::test_cart_total_includes_shipping"


@pytest.mark.parametrize(
    ("given", "line", "ticked"),
    [
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "passed",
                "test_changed": True,
                "local_checks_passed": True,
            },
            "Checked: `test_cart_total_includes_shipping` passed.",
            True,
            id="checked",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "passed",
                "test_changed": True,
                "local_checks_passed": False,
            },
            "Claimed: `test_cart_total_includes_shipping` passed; the checks did not.",
            False,
            id="claimed",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "failed",
                "test_changed": True,
                "local_checks_passed": False,
            },
            "Not met: `test_cart_total_includes_shipping` failed.",
            False,
            id="not-met-failed",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": None,
                "test_changed": True,
                "local_checks_passed": True,
            },
            "Skipped here: `test_cart_total_includes_shipping` was skipped: "
            "the local run did not report it; CI decides.",
            False,
            id="changed-test-not-in-results-ci-decides",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": None,
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Not met: `test_cart_total_includes_shipping` was not found.",
            False,
            id="not-met-not-in-results",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": True,
                "test_result": "passed",
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Checked: `test_cart_total_includes_shipping` passed (unchanged on this branch).",
            True,
            id="checked-already-on-main",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": None,
                "junit_present": True,
                "test_result": None,
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Not met: no evidence was named.",
            False,
            id="not-met-no-evidence-named",
        ),
        pytest.param(
            {
                "report_present": False,
                "named_test": None,
                "junit_present": True,
                "test_result": None,
                "test_changed": False,
                "local_checks_passed": True,
            },
            "Unknown: the engine left no report.",
            False,
            id="unknown-no-report",
        ),
        pytest.param(
            {
                "report_present": True,
                "named_test": NAMED,
                "junit_present": False,
                "test_result": None,
                "test_changed": True,
                "local_checks_passed": False,
            },
            "Unknown: the checks name no tests.",
            False,
            id="unknown-checks-name-no-tests",
        ),
    ],
)
def test_each_evidence_row_of_git_r14(given: dict[str, object], line: str, *, ticked: bool) -> None:
    """Each row of the GIT-R14 table writes its line, ticked only for Checked.

    The line shows the test's name, the part after ``::`` -- the file path
    the report named it by never appears.
    """
    evidence = criterion_evidence(1, "The cart total includes shipping.", **given)  # type: ignore[arg-type]

    assert evidence.evidence == line
    assert evidence.ticked is ticked
    assert evidence.text == "The cart total includes shipping."
    assert "test_cart.py" not in evidence.evidence


CHECKED = CriterionEvidence(
    n=1, text="The cart total includes shipping.", evidence="Checked: `test_cart_total` passed."
)
NOT_MET = CriterionEvidence(
    n=1, text="The cart total includes shipping.", evidence="Not met: no evidence was named."
)


@pytest.mark.parametrize(
    ("given", "complete", "draft", "labels"),
    [
        pytest.param(
            {"evidence": (CHECKED,)},
            True,
            False,
            (),
            id="complete-all-checked",
        ),
        pytest.param(
            {},
            True,
            False,
            (),
            id="complete-no-criteria-named",
        ),
        pytest.param(
            {"evidence": (CHECKED,), "partial_reason": "the delivery ran out of time"},
            False,
            True,
            (LABEL_PARTIAL, LABEL_NEEDS_SPLIT),
            id="partial-out-of-time-even-all-checked",
        ),
        pytest.param(
            {"evidence": (CHECKED,), "checks_failed": True},
            False,
            True,
            (LABEL_PARTIAL,),
            id="failed-local-checks",
        ),
        pytest.param(
            {"evidence": (NOT_MET,)},
            False,
            True,
            (LABEL_PARTIAL,),
            id="failed-criterion-not-checked",
        ),
        pytest.param(
            {"evidence": (CHECKED,), "stopped": True},
            False,
            True,
            (LABEL_PARTIAL, LABEL_NEEDS_HUMAN),
            id="stopped-by-the-operator",
        ),
    ],
)
def test_every_attempt_end_leaves_exactly_one_state_of_git_r19(
    given: dict[str, object], labels: tuple[str, ...], *, complete: bool, draft: bool
) -> None:
    """One record decides draft, labels and leaving draft, together (GIT-R19).

    Complete is the only state that is not a draft, carries no label, and
    may be taken out of draft by dev-org; every other state is a draft
    labelled ``partial`` (plus its own second label where the rule names
    one).
    """
    outcome = attempt_outcome(**given)  # type: ignore[arg-type]

    assert outcome.complete is complete
    assert outcome.draft is draft
    assert outcome.labels == labels
    assert outcome.may_take_out_of_draft is complete


def test_a_complete_word_with_unchecked_evidence_cannot_disagree() -> None:
    """A record built saying complete still reads its own evidence (GIT-R15).

    Completeness is derived from the evidence lines and the checks, never
    from the kind word alone, so a hand-built or stale record cannot make
    the status line, the ticks and the draft flag disagree.
    """
    outcome = AttemptOutcome(kind=OUTCOME_COMPLETE, evidence=(NOT_MET,))

    assert outcome.complete is False
    assert outcome.draft is True
    assert outcome.labels == (LABEL_PARTIAL,)
    assert outcome.may_take_out_of_draft is False

    failed_checks = AttemptOutcome(kind=OUTCOME_COMPLETE, evidence=(CHECKED,), checks_failed=True)
    assert failed_checks.complete is False
    assert failed_checks.draft is True


def test_after_a_merge_dev_org_ticks_the_checked_criteria_and_no_other():
    """A merged PR ticks each checked criterion and no other (GIT-R24 step 2).

    After a merge dev-org ticks exactly the boxes the PR showed as checked,
    matched by number; a ``Not met`` verdict leaves its box standing. So a
    closed issue reads its real state, and the box is driven by the evidence,
    never by a box a person ticked in the issue.
    """
    body = "## Acceptance criteria\n- [ ] One is met\n- [ ] Two is not\n"
    verdicts = (
        CriterionVerdict(1, "One is met", VerdictKind.CHECKED, "Checked: `test_one` passed."),
        CriterionVerdict(2, "Two is not", VerdictKind.NOT_MET, "Not met: no evidence was named."),
    )

    ticked = tick_criteria_in_body(body, verdicts)

    assert "- [x] One is met" in ticked
    assert "- [ ] Two is not" in ticked


class _TitleWriter(PrBodyMixin):
    """The body writer alone, run in this repository so its own pr-body check is the real one."""

    engine_budget_s = 600
    engine_name = "claude"
    model = "opus"
    session_id = "s-2263"

    def __init__(self, forced: tuple[str, ...] = ()) -> None:
        """Start with no trace records; ``forced`` faults replace the real check's."""
        self.events: list[dict[str, object]] = []
        self.forced = forced

    def _now(self) -> datetime:
        return datetime(2026, 12, 20, 3, 10, tzinfo=UTC)

    def _emit(self, record: dict[str, object]) -> None:
        self.events.append(record)

    def _active_dir(self) -> pathlib.Path:
        return ROOT

    def _git(self, *args: str) -> str:
        del args
        return ""

    def _changed_paths(self, branch: str) -> list[str]:
        del branch
        return ["src/dev_org/history.py"]

    def _commit_subjects(self, branch: str) -> list[str]:
        del branch
        return ["fix: Keep the history of a run when it ends early"]

    def _pr_body_faults(self, body: str) -> list[str]:
        """The real check's faults, or the ones a test forces on every text."""
        return list(self.forced) if self.forced else super()._pr_body_faults(body)

    def no_report_body(self, title: str) -> str:
        """The body dev-org writes itself when the engine left no report."""
        return self._pr_body(
            PrFacts(
                external_id="GH-2235",
                branch="deliver/GH-2235",
                title=title,
                verification=CHECKS_PASSED,
                verified_head="abc1234",
                outcome=attempt_outcome(),
            ),
            report=None,
            budget_s=600,
        )

    def usage_body(self, usage: tuple[Mapping[str, object], ...], head: str) -> str:
        """The body dev-org writes for an attempt at ``head`` whose sessions reported ``usage``."""
        facts = PrFacts(
            external_id="GH-5889",
            branch="deliver/GH-5889",
            title="Improve the docs",
            verification=CHECKS_PASSED,
            verified_head=head,
            outcome=attempt_outcome(),
            usage=usage,
        )
        return self._pr_body(facts, report=None, budget_s=600)

    def faults(self, body: str) -> list[str]:
        """The pr-body check's fault lines for ``body``."""
        return self._pr_body_faults(body)

    def mend(self, body: str) -> tuple[str, bool]:
        """Mend ``body`` as the runner does; the text and whether it opens as a draft."""
        mended = self._mended_pr_body(
            body,
            PrFacts(
                external_id="GH-2235",
                branch="deliver/GH-2235",
                title="Improve the docs",
                verification=CHECKS_PASSED,
                verified_head="abc1234",
                outcome=attempt_outcome(),
            ),
            task=cast("Any", SimpleNamespace(id="task-1")),
            attempt=cast("Any", SimpleNamespace(id="attempt-1")),
        )
        return mended, self._opens_as_draft(draft=False)


CHECKS_PASSED: dict[str, object] = {
    "ran_any": True,
    "results": [{"command": "dev-org check", "passed": True, "tail": []}],
}
PATH_TITLE = "Keep the run's history when history.py stops early"


def test_a_title_holding_a_path_is_quoted_under_the_details_and_passes_the_check() -> None:
    """Criterion 1: dev-org's own text for a title holding history.py passes its own check."""
    writer = _TitleWriter()

    body = writer.no_report_body(PATH_TITLE)

    intent = body.split("## Intent", 1)[1].split("## ", 1)[0]
    details = body.split("## The details", 1)[1]
    assert "history.py" not in intent
    assert f'"{PATH_TITLE}"' in details
    assert writer.faults(body) == []


def test_a_plain_title_still_stands_in_the_intent() -> None:
    """A title with no path or code keeps its place in the intent, as before."""
    body = _TitleWriter().no_report_body("Improve the docs")

    assert 'The engine left no report. The issue says: "Improve the docs".' in body
    assert "The issue's title:" not in body


def test_a_rebuilt_text_that_still_fails_opens_as_a_draft_with_its_faults() -> None:
    """Criterion 2: dev-org's own text that fails its check opens as a draft, the faults listed."""
    writer = _TitleWriter(forced=("BLOCK: no Made by: line",))

    body, draft = writer.mend("## Why\nNo layout.\n")

    assert draft
    assert "so it opens as a draft: BLOCK: no Made by: line" in body


class _VerdictWriter(_TitleWriter):
    """The body writer, fed one criterion's verdict and one check's result."""

    def body_for(self, evidence: str, verification: dict[str, object]) -> str:
        """The whole body for one criterion carrying ``evidence``."""
        criterion = CriterionEvidence(n=1, text="The cart total includes shipping", evidence=evidence)
        return self._pr_body(
            PrFacts(
                external_id="GH-2235",
                branch="deliver/GH-2235",
                title="Improve the docs",
                verification=verification,
                verified_head="abc1234def",
                outcome=attempt_outcome(evidence=(criterion,)),
            ),
            report=None,
            budget_s=600,
        )


#: Each verdict's evidence line, and the box it gives (issue #2382: the text stays as on main).
VERDICT_LINES = {
    "met": ("Checked: `test_cart_total` passed.", "x"),
    "not-met": ("Not met: `test_cart_total` failed.", " "),
    "claimed": ("Claimed: `test_cart_total` passed; the checks did not.", " "),
    "skipped": ("Skipped here: `test_cart_total` was skipped: needs a database; CI decides.", " "),
}


@pytest.mark.parametrize("verdict", sorted(VERDICT_LINES))
def test_each_verdict_reads_in_the_body_as_on_main(verdict: str) -> None:
    """Criterion 2 of issue #2382: met, not met, claimed and skipped keep their text and box."""
    line, box = VERDICT_LINES[verdict]

    body = _VerdictWriter().body_for(line, CHECKS_PASSED)

    criteria = body.split("## Acceptance criteria\n\n", 1)[1].split("\n\n", 1)[0]
    assert criteria == f"- [{box}] 1. The cart total includes shipping.\n      {line}"


#: The checked part for each local check result, as main writes it.
CHECKED_TEXTS: dict[str, tuple[dict[str, object], str]] = {
    "passed": (
        {"results": [{"command": "dev-org check", "passed": True, "elapsed_s": 42}], "budget_s": 900},
        (
            "- Local checks at abc1234: `dev-org check`: passed (42s).\n"
            "Verification bound: 900s (derived from the suite's measured duration). This run measured 42s."
        ),
    ),
    "failed": (
        {"results": [{"command": "dev-org check", "passed": False, "tail": ["boom"]}]},
        "- Local checks at abc1234: `dev-org check`: FAILED.\n\n```text\nboom\n```\n",
    ),
    "not-run": ({"results": []}, "Local checks: not run."),
}


@pytest.mark.parametrize("result", sorted(CHECKED_TEXTS))
def test_each_check_result_reads_in_the_body_as_on_main(result: str) -> None:
    """Criterion 2 of issue #2382: the part saying how it was checked keeps its text."""
    verification, expected = CHECKED_TEXTS[result]
    met = VERDICT_LINES["met"][0]

    body = _VerdictWriter().body_for(met, verification)

    checked = body.split("## How it was checked\n", 1)[1].split("\n## ", 1)[0]
    assert checked.rstrip("\n") == expected.rstrip("\n")


#: The function that writes the checked part, and every function split out of it.
CHECKED_PARTS = {"_checked_text", "_check_line", "_tail_block", "_bound_line", "_last_elapsed", "_elapsed"}


def test_the_checked_part_is_written_by_small_functions() -> None:
    """Criterion 1 of issue #2382: each piece measures 10 or less, counted as the quality view counts."""
    tree = ast.parse(
        (ROOT / "src/dev_org/core/delivery/steps/delivery/pr_body.py").read_text(encoding="utf-8")
    )
    measured = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    assert measured.keys() >= CHECKED_PARTS
    assert {name: measured[name] for name in CHECKED_PARTS if measured[name] > 10} == {}


#: Two sessions of one attempt, the work and a helper, each naming its time, tokens and money.
_CLAIMED_USAGE: tuple[dict[str, object], ...] = (
    {
        "latency_ms": 400_000,
        "tokens_in": 30_000,
        "tokens_out": 6_000,
        "money": {"amount": "0.09", "currency": "USD"},
    },
    {
        "latency_ms": 62_000,
        "tokens_in": 4_000,
        "tokens_out": 1_000,
        "money": {"amount": "0.03", "currency": "USD"},
    },
)

#: A session whose engine named no time, tokens or money, though the settings hold a price.
_UNCLAIMED_USAGE: tuple[dict[str, object], ...] = (
    {"latency_ms": None, "tokens_in": None, "tokens_out": None, "price_per_million_in": "2"},
)


def _usage_body(usage: tuple[dict[str, object], ...], head: str = "abc1234") -> str:
    """The body dev-org writes for an attempt whose sessions reported ``usage``."""
    return _TitleWriter().usage_body(usage, head)


def _used(body: str) -> list[str]:
    """The ``Used`` lines in the details of ``body``."""
    details = body.split("## The details", 1)[1]
    return [line for line in details.splitlines() if line.startswith("- Used:")]


def test_the_details_give_engine_time_tokens_and_money_each_claimed() -> None:
    """Issue #5889, criterion 1: the details name what the engine claimed, and the body passes its check."""
    body = _usage_body(_CLAIMED_USAGE)

    assert _used(body) == ["- Used: 7m 42s (claimed), 41k tokens (claimed), USD 0.12 (claimed)."]
    assert _TitleWriter().faults(body) == []


def test_a_figure_the_engine_did_not_report_reads_unknown_never_an_estimate() -> None:
    """Issue #5889, criterion 2: no time, tokens or money reported reads unknown, a price never used."""
    assert _used(_usage_body(_UNCLAIMED_USAGE)) == [
        "- Used: engine time unknown, tokens unknown, money unknown."
    ]
    assert _used(_usage_body(())) == ["- Used: engine time unknown, tokens unknown, money unknown."]
    floor = (_CLAIMED_USAGE[0], _UNCLAIMED_USAGE[0])
    assert _used(_usage_body(floor)) == [
        "- Used: at least 6m 40s (claimed), at least 36k tokens (claimed), at least USD 0.09 (claimed)."
    ]


class _BodyHost:
    """A pull request host that keeps every body written over a pull request."""

    def __init__(self) -> None:
        self.bodies: list[str] = []

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        del pr
        self.bodies.append(body)

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        del pr


def test_each_push_writes_the_body_again_with_that_attempts_newest_values() -> None:
    """Issue #5889, criterion 3: a kept draft and a ready pull request both get the newest values."""
    host = _BodyHost()
    first = _usage_body(_UNCLAIMED_USAGE, head="aaa1111")
    newest = _usage_body(_CLAIMED_USAGE, head="bbb2222")

    assert draft_body.refresh(host, pr="5889", body=first, draft=True)
    assert draft_body.refresh(host, pr="5889", body=newest, draft=True)
    require_ready(host, "5889", newest, RuntimeError)

    assert [_used(body) for body in host.bodies] == [
        ["- Used: engine time unknown, tokens unknown, money unknown."],
        ["- Used: 7m 42s (claimed), 41k tokens (claimed), USD 0.12 (claimed)."],
        ["- Used: 7m 42s (claimed), 41k tokens (claimed), USD 0.12 (claimed)."],
    ]
