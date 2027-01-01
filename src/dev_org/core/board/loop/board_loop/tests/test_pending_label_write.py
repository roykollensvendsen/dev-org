"""The loop skips an issue while a label write for it has not reached GitHub (BOARD-R39, issue #5738)."""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop, holding_label_writes
from dev_org.core.board.loop.board_loop.label_writes import LabelWrite
from dev_org.entries.commands.work.already_on_main import already_on_main
from dev_org.model.board.board import BoardIssue

_NO_COMMITS = "GitHub 422: No commits between main and devorg/1-the-thing"
_ENDED = f"{_NO_COMMITS}. The work is already on main in commit 3f2a9c1; nothing to change."


def _slice(number: str, path: str) -> BoardIssue:
    """A ready slice that declares one file of its own."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=body)


class _Labels:
    """A label board double that fails while ``down`` is set."""

    def __init__(self) -> None:
        self.down = True
        self.calls: list[tuple[str, str, object]] = []

    def write(self) -> None:
        """One label write: refused while GitHub is down."""
        self.calls.append(("write", "", self.down))
        if self.down:
            msg = "GitHub 502: Bad Gateway"
            raise RuntimeError(msg)

    def comment(self, external_id: str, body: str) -> None:
        self.calls.append(("comment", external_id, body))

    def remove_label(self, external_id: str, label: str) -> None:
        self.write()
        self.calls.append(("remove_label", external_id, label))

    def close_as_duplicate(self, external_id: str, of_issue: int) -> None:
        self.calls.append(("close", external_id, of_issue))

    def merged_work(self) -> list[tuple[int, int, frozenset[str]]]:
        return []


class _Run:
    """A loop over two issues, with the deliveries and events it made."""

    def __init__(self, deliver_fails: frozenset[str] = frozenset()) -> None:
        self.started: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        self.deliver_fails = deliver_fails
        board = [_slice("1", "src/a.py"), _slice("2", "src/b.py")]
        self.loop = BoardLoop(fetch=lambda: list(board), deliver=self.deliver, on_event=self.on_event)

    def deliver(self, chosen: BoardIssue) -> str:
        self.started.append(chosen.external_id)
        if chosen.external_id in self.deliver_fails:
            raise RuntimeError(_ENDED)
        return f"PR-{chosen.external_id}"

    def on_event(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))

    def skip_reasons(self, external_id: str) -> list[str]:
        return [
            str(payload["reason"])
            for kind, payload in self.events
            if kind == "loop.skipped" and payload.get("external_id") == external_id
        ]


def _fail_label_write(run: _Run, labels: _Labels, external_id: str) -> None:
    """Make one label write for the issue fail, as a step of the loop would."""
    write = LabelWrite(external_id, "needs:human", "add", labels.write)
    assert not run.loop.label_writes.attempt(write)


def test_an_issue_with_a_failed_label_write_is_skipped_with_the_write_named() -> None:
    run, labels = _Run(), _Labels()
    _fail_label_write(run, labels, "1")

    chosen = run.loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "2"
    reasons = run.skip_reasons("1")
    assert any("label write has not reached GitHub" in r and "'needs:human'" in r for r in reasons)


def test_the_failed_write_is_tried_at_every_look_and_frees_the_issue_once_it_lands() -> None:
    run, labels = _Run(), _Labels()
    _fail_label_write(run, labels, "1")

    run.loop.run_once()  # GitHub still down: the write fails again, issue 2 goes
    labels.down = False
    chosen = run.loop.run_once()  # the write lands, and issue 1 can be picked

    assert [call[2] for call in labels.calls if call[0] == "write"] == [True, True, False]
    kinds = [kind for kind, _ in run.events]
    assert "board.label_write_failed" in kinds
    assert "board.label_written" in kinds
    assert chosen is not None
    assert chosen.external_id == "1"
    assert run.started == ["2", "1"]


def test_other_issues_are_delivered_while_a_label_write_is_pending() -> None:
    run, labels = _Run(), _Labels()
    _fail_label_write(run, labels, "1")

    first = run.loop.run_once()
    second = run.loop.run_once()

    assert first is not None
    assert first.external_id == "2"
    assert second is None  # issue 1 still waits; nothing else is left
    assert run.started == ["2"]
    assert run.loop.label_writes.reason("1") is not None


def test_the_already_on_main_stop_holds_its_issue_when_taking_off_ready_fails() -> None:
    run, labels = _Run(deliver_fails=frozenset({"1"})), _Labels()
    run.loop.already_on_main = holding_label_writes(already_on_main(labels), run.loop.label_writes)

    run.loop.run_once()  # issue 1's work is on main: the stop takes off ready, and GitHub refuses
    run.loop.run_once()

    assert ("comment", "1", run_comment(labels)) in labels.calls
    assert any("taking off the label 'ready'" in reason for reason in run.skip_reasons("1"))
    assert run.started == ["1", "2"]
    labels.down = False
    run.loop.run_once()
    assert ("remove_label", "1", "ready") in labels.calls
    assert run.loop.label_writes.reason("1") is None


def run_comment(labels: _Labels) -> object:
    """The comment the stop posted on the issue."""
    return next(call[2] for call in labels.calls if call[0] == "comment")
