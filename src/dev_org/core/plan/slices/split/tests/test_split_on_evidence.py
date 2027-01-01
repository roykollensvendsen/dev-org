"""Splitting on delivery evidence: an issue that ends unfinished twice.

t-GH-909: dev-org judges an issue too big not only by the counts of BOARD-R5
but by its own history. An issue whose deliveries keep ending as an
unfinished draft — the work still in a draft when the attempt ran out of
time — is asked for a split on that evidence before a third delivery is
spent. These tests pin the two halves: the evidence is read (an issue that
ended unfinished twice in a row is marked ``needs:split``, has the ready
label taken off, and is asked for a split), and the loop runs that marking
each cycle so the third pick never starts. The split note names the
evidence — how many attempts ended unfinished and which criteria were still
unmet in the last draft — and flags any criterion only the owner can carry
out (a second machine, the owner's hands) as an owner-run part of its own.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from tests.test_board_loop import issue as slice_issue

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate import comments
from dev_org.core.plan.groom import split_evidence
from dev_org.core.plan.groom.split_evidence import (
    UNFINISHED_IN_A_ROW,
    AttemptEnding,
    flag_split_on_evidence,
    split_unfinished_reasons,
)
from dev_org.core.plan.slices.split import SPLIT_MARKER, SplitPart, SplitProposal
from dev_org.entries.commands.work import evidence_split
from dev_org.model.slices import slice_parser

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue


class EvidenceBoard:
    """An in-memory board for the evidence split: issues, comments, labels."""

    def __init__(self, issues: dict[str, dict[str, object]]) -> None:
        """Keep the given issues and an empty comment store, and record actions."""
        self.issues = issues
        self.comments: dict[str, list[str]] = {}
        self.writes: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """One issue's current title, body, and labels."""
        return self.issues[external_id]

    def issue_comments(self, external_id: str) -> list[str]:
        """The issue's comments as written, in order."""
        return self.comments.get(external_id, [])

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Record one comment on an issue."""
        self.writes.append(f"comment #{external_id}")
        self.comments.setdefault(external_id, []).append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Record one added label, leaving the others alone."""
        self.writes.append(f"label+ {label} #{external_id}")
        labels = self.issues[external_id]["labels"]
        if isinstance(labels, list) and label not in labels:
            labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Record one removed label, leaving the others alone."""
        self.writes.append(f"label- {label} #{external_id}")
        labels = self.issues[external_id]["labels"]
        if isinstance(labels, list) and label in labels:
            labels.remove(label)


def _issue(number: str, *, labels: tuple[str, ...] = ()) -> BoardIssue:
    """A slice issue carrying exactly the given labels (ready, delivery added).

    The caller may name ``needs:split``; ``ready`` and ``type:delivery`` are
    added only when absent, so the issue matches the board the test builds.
    """
    present = set(labels)
    present.add("type:delivery")
    return slice_issue(number, labels=tuple(present))


def _ending(*, finished: bool, unmet: tuple[int, ...] = (), owner_run: tuple[int, ...] = ()) -> AttemptEnding:
    """One delivery ending for the evidence, with defaults for the rest."""
    return AttemptEnding(finished=finished, unmet=unmet, owner_run=owner_run)


def _board() -> EvidenceBoard:
    """A board holding one open, ready delivery issue, number 91."""
    return EvidenceBoard(
        {
            "91": {
                "body": "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n",
                "labels": ["ready", "type:delivery"],
            }
        }
    )


def _flag_hook(monkeypatch) -> None:
    """Make ``post_split_note`` write through the fake board, as a success."""

    def fake_post(board_, issue, *, body):  # type: ignore[no-untyped-def]
        if isinstance(board_, EvidenceBoard):
            board_.add_issue_comment(str(issue), body)
        return comments.PostResult(posted=True, kind="split", body=body)

    monkeypatch.setattr(split_evidence, "post_split_note", fake_post)


def test_unfinished_twice_is_evidence_but_once_or_a_finish_is_not():
    """The evidence holds only for two unfinished ends in a row.

    One unfinished attempt, or a finished delivery among the last ones, is
    no evidence: the issue may still be ready to deliver. Two unfinished
    attempts in a row — the last two both left the work in a draft — are.
    """
    assert split_unfinished_reasons([_ending(finished=False)]) == ()
    assert split_unfinished_reasons([_ending(finished=False), _ending(finished=True)]) == ()
    assert split_unfinished_reasons([_ending(finished=True), _ending(finished=False)]) == ()

    assert UNFINISHED_IN_A_ROW == 2
    reasons = split_unfinished_reasons([_ending(finished=False), _ending(finished=False, unmet=(1, 3))])
    assert reasons
    assert "ended unfinished" in reasons[0]
    assert "two times" in reasons[0]
    assert "criterion 1 and 3" in reasons[1]


def test_the_count_names_only_the_unfinished_run_since_the_last_finish():
    """An unfinished end before a finished delivery is not part of the run.

    The note says how many times the issue ended unfinished in a row, so an
    older unfinished attempt that a finished delivery followed is left out.
    """
    history = [
        _ending(finished=False),
        _ending(finished=True),
        _ending(finished=False),
        _ending(finished=False),
        _ending(finished=False),
    ]
    reasons = split_unfinished_reasons(history)
    assert "three times in a row" in reasons[0]


def test_the_reasons_name_the_owner_run_criteria():
    """A criterion needing a second machine is named as owner-run (AC3).

    The last unfinished draft showed criterion 2 needs a machine dev-org
    cannot reach, so the evidence repeats that: the note flags it as an
    owner-run part of its own.
    """
    reasons = split_unfinished_reasons(
        [_ending(finished=False), _ending(finished=False, unmet=(2,), owner_run=(2,))]
    )
    assert any("owner-run" in reason for reason in reasons)
    flagged = next(reason for reason in reasons if "owner-run" in reason)
    assert "criterion 2" in flagged


def test_flag_marks_the_issue_split_and_removes_ready(monkeypatch):
    """AC1: a twice-unfinished issue is marked ``needs:split`` and loses ready.

    The loop then reads the board again, the issue no longer carries the
    ready label and is never picked a third time.
    """
    board = _board()
    _flag_hook(monkeypatch)

    flags = flag_split_on_evidence(
        board,
        [_issue("91", labels=("ready",))],
        endings={"91": [_ending(finished=False), _ending(finished=False, unmet=(1, 2))]},
    )
    assert len(flags) == 1
    assert flags[0].external_id == "91"
    assert "needs:split" in board.issues["91"]["labels"]  # type: ignore[operator]
    assert "ready" not in board.issues["91"]["labels"]  # type: ignore[operator]
    assert any(name == "label- ready #91" for name in board.writes)
    assert board.comments["91"]


def test_an_issue_already_asked_is_never_asked_again(monkeypatch):
    """The durable split note means the offer is made once (ADR-DEV-029).

    An issue that already carries ``needs:split`` — from the operator or an
    earlier pass — or that already has a split note is skipped, so dev-org
    never asks the same question twice.
    """
    flagged = _board()
    flagged.issues["91"]["labels"] = ["needs:split", "type:delivery"]
    _flag_hook(monkeypatch)
    endings = {"91": [_ending(finished=False), _ending(finished=False)]}
    result = flag_split_on_evidence(flagged, [_issue("91", labels=("needs:split",))], endings=endings)
    assert result == []
    assert flagged.writes == []

    offered = _board()
    offered.comments["91"] = [f"bang\n\n{SPLIT_MARKER}\n"]
    result = flag_split_on_evidence(offered, [_issue("91", labels=("ready",))], endings=endings)
    assert result == []
    assert offered.writes == []


def test_a_proposal_rides_on_the_note_when_the_producer_gives_one(monkeypatch):
    """AC1: the split note carries the proposal the producer built.

    When a proposal meets BOARD-R29 it is validated and rides in the note,
    so ``dev-org approve`` can carry it out; the status names the proposal.
    """
    board = _board()
    board.issues["91"]["body"] = (
        "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n- [ ] Three.\n- [ ] Four.\n\n"
    )
    _flag_hook(monkeypatch)
    proposal = SplitProposal(
        kind="split",
        parts=(
            SplitPart(part=1, criteria=(1, 2), title="First slice"),
            SplitPart(part=2, criteria=(3, 4), title="Second slice"),
        ),
    )

    flags = flag_split_on_evidence(
        board,
        [_issue("91", labels=("ready",))],
        endings={"91": [_ending(finished=False), _ending(finished=False)]},
        propose=lambda _: proposal,
    )
    assert flags[0].status == "proposed"
    body = board.comments["91"][0]
    assert SPLIT_MARKER in body  # so approve can read the proposal back


# --- the loop runs the marking each cycle, before a pick -------------------


def test_the_loop_runs_the_evidence_step_before_a_pick():
    """AC1: the loop's split step runs the evidence flag each cycle, before a pick.

    The caller hands the loop one split step that runs the size step and then
    the evidence step, so the marking lands before a candidate is chosen.
    """
    calls: list[str] = []

    def size_step() -> str:
        calls.append("size")
        return "no large slice"

    def evidence_step() -> str:
        calls.append("evidence")
        return "#91 flagged"

    events: list[str] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda issue: str(issue.external_id),
        propose_splits=evidence_split.both_split_steps(size_step, evidence_step),
        on_event=lambda kind, payload: events.append(f"{kind}:{payload.get('flags', '')}"),
    )
    loop.run(max_cycles=1, interval_s=0)
    assert calls == ["size", "evidence"]
    assert "loop.split_proposal:no large slice; #91 flagged" in events


def test_a_raising_size_step_still_runs_the_evidence_step_and_is_journaled():
    """A failing split step never stops the loop, nor skips the evidence step.

    The size step raises; the evidence step still runs, and the raise reaches
    the loop, which journals it as ``loop.split_proposal_failed``.
    """
    calls: list[str] = []

    def size_step() -> str:
        message = "the board is unreadable"
        raise RuntimeError(message)

    def evidence_step() -> str:
        calls.append("evidence")
        return "no issue ended unfinished twice"

    events: list[str] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda issue: str(issue.external_id),
        propose_splits=evidence_split.both_split_steps(size_step, evidence_step),
        on_event=lambda kind, _: events.append(kind),
    )
    loop.run(max_cycles=1, interval_s=0)
    assert calls == ["evidence"]
    assert "loop.split_proposal_failed" in events


def test_a_criterion_needing_a_second_machine_is_an_owner_run_part(monkeypatch):
    """AC3: the issue's own words flag a criterion only the owner can run.

    The trace named no owner-run criterion, but criterion 2 needs a second
    machine, so the note names it as an owner-run part of its own.
    """
    board = EvidenceBoard(
        {
            "91": {
                "body": (
                    "## Acceptance criteria\n\n- [ ] The loop marks it.\n"
                    "- [ ] A delivery on a second machine reaches the hub.\n\n"
                ),
                "labels": ["ready"],
            }
        }
    )
    _flag_hook(monkeypatch)

    flags = flag_split_on_evidence(
        board,
        [_issue("91", labels=("ready",))],
        endings={"91": [_ending(finished=False), _ending(finished=False, unmet=(1, 2))]},
    )
    assert len(flags) == 1
    note = board.comments["91"][-1]
    assert "An owner-run part: criteria 2." in note
    assert "still unmet in the last draft: criterion 1 and 2" in note
    criteria = slice_parser.parse_slice(str(board.issues["91"]["body"])).criteria
    assert split_evidence.owner_run_criteria(criteria) == (2,)


def test_the_trace_counts_drafts_as_unfinished_and_skips_early_failures(tmp_path):
    """AC1: a failure before any pull request neither counts nor breaks a run.

    Two draft endings with a crash between them are still two unfinished in a
    row; a ready pull request is a finished delivery.
    """

    def ended(issue: str, **payload: object) -> str:
        return json.dumps({"event_type": "delivery.ended", "external_id": issue, "payload": payload})

    trace = tmp_path / "follow.jsonl"
    trace.write_text(
        "\n".join(
            [
                ended("5", pr_opened=True, draft=False),
                ended("7", pr_opened=True, draft=True, partial=True),
                ended("7", pr_opened=False, draft=False),
                ended("7", pr_opened=True, draft=False, partial=True),
            ]
        )
        + "\n"
    )
    endings = evidence_split.delivery_ending_evidence(trace)
    assert [e.finished for e in endings["5"]] == [True]
    assert [e.finished for e in endings["7"]] == [False, False]
    assert split_unfinished_reasons(endings["7"])
