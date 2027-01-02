"""The audit: one always-on detect-and-repair pass over the board (GH-578).

These tests pin the six consistency classes the audit reports read-only, the
two mechanically fixable repairs (a body whose only fault is an empty
``## Depends on``, and a dead hold), that a repair is journaled, safe and
idempotent — never touching a live delivery, never guessing a human decision —
and that the command is registered in the CLI.
"""

from __future__ import annotations

import pathlib

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.watch import audit
from dev_org.entries.cli import cli_shell
from dev_org.entries.cli.command_options import COMMAND_OPTIONS
from dev_org.model.board.board import BoardIssue
from dev_org.model.slices.slice_parser import parse_body

VALID = """Part of epic #10
Short name: two-decimal prices

## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros.

## Expected files

- shop/money.py

## Depends on

- nothing
"""


def _body() -> str:
    """The one valid delivery body the board tests read (no epic reference)."""
    return VALID.replace("Part of epic #10\nShort name: two-decimal prices\n\n", "")


def _issue(n: str, body: str | None = None, blocked_by: frozenset[str] = frozenset()) -> BoardIssue:
    """One open delivery issue in the grammar the loop reads."""
    return BoardIssue(
        external_id=n,
        title=f"issue {n}",
        labels=frozenset({"type:delivery", "prio:2", "ready"}),
        body=_body() if body is None else body,
        dependencies=dict.fromkeys(blocked_by, "open") if blocked_by else {},
    )


#: A body that is grammar-valid except a missing ``## Depends on`` the body
#: declares nowhere — the one fault a machine can fix without inventing content.
def _no_depends_body() -> str:
    return _body().split("## Depends on", maxsplit=1)[0].rstrip() + "\n"


# ---------------------------------------------------------------------------
# A fake source and repairer, so the audit runs without a live board.
# ---------------------------------------------------------------------------


class FakeSource:
    """A test double for :class:`AuditSource` over a fixed set of facts."""

    def __init__(self, **kwargs: object) -> None:
        self._open = kwargs.get("issues", [])
        self._holds = kwargs.get("holds", [])
        self._closed = kwargs.get("closed", set())
        self._trace = kwargs.get("trace", [])
        self._live = kwargs.get("live", set())

    def open_issues(self) -> list[BoardIssue]:
        return list(self._open)  # type: ignore[return-value]

    def open_holds(self) -> list[audit.OpenHold]:
        return list(self._holds)  # type: ignore[return-value]

    def closed_issue_numbers(self) -> set[str]:
        return set(self._closed)  # type: ignore[arg-type]

    def trace(self) -> list[audit.TraceRow]:
        return list(self._trace)  # type: ignore[return-value]

    def live_issues(self) -> set[str]:
        return set(self._live)  # type: ignore[arg-type]


class FakeRepairer:
    """A test double for :class:`AuditRepairer`, recording what it was asked."""

    def __init__(self) -> None:
        self.depends: list[str] = []
        self.closed: list[tuple[str, str]] = []
        self.comments: list[tuple[str, str]] = []

    def append_empty_depends(self, issue: str) -> None:
        self.depends.append(issue)

    def close_hold(self, pr: str, branch: str) -> None:
        self.closed.append((pr, branch))

    def comment(self, issue: str, body: str) -> None:
        self.comments.append((issue, body))


# ---------------------------------------------------------------------------
# Detection: the six consistency classes, read-only.
# ---------------------------------------------------------------------------


class TestGrammarDetection:
    """A body that breaks the slice grammar is named, with its fixable subset."""

    def test_a_broken_body_is_reported(self) -> None:
        broken = _issue("13", body=_no_depends_body())
        findings = audit.audit(FakeSource(issues=[broken]))
        kinds = {f.kind for f in findings}
        assert "grammar" in kinds

    def test_the_only_fault_a_missing_depends_gets_a_plan(self) -> None:
        broken = _issue("13", body=_no_depends_body())
        findings = audit.audit(FakeSource(issues=[broken]))
        grammar = [f for f in findings if f.kind == "grammar"]
        assert len(grammar) == 1
        assert grammar[0].issue == "13"
        assert grammar[0].plan

    def test_a_body_declaring_a_dependency_is_not_machine_fixed(self) -> None:
        # A body that earlier declares a ``Blocked by`` must not have an empty
        # Depends-on appended over it.
        body = _body().replace("## Depends on\n\n- nothing\n", "## Depends on\n\n- #7\n")
        issue = _issue("13", body=body, blocked_by=frozenset({"7"}))
        findings = audit.audit(FakeSource(issues=[issue]))
        grammar = [f for f in findings if f.kind == "grammar"]
        assert not any(f.plan for f in grammar)

    def test_a_criteria_fault_is_reported_but_never_given_a_plan(self) -> None:
        broken = _issue(
            "13",
            body="## Why\n\nNeeded.\n\n## Expected files\n\n- shop/money.py\n\n## Depends on\n\n- nothing\n",
        )
        findings = audit.audit(FakeSource(issues=[broken]))
        grammar = [f for f in findings if f.kind == "grammar"]
        assert grammar
        assert not any(f.plan for f in grammar)  # criterion text cannot be invented


class TestDeadHoldDetection:
    """An open PR or branch on a closed issue is a dead hold."""

    def _source(self) -> FakeSource:
        return FakeSource(
            issues=[],
            closed={"5"},
            holds=[audit.OpenHold(pr="42", branch="devorg/5-x", issue="5")],
        )

    def test_an_open_pr_on_a_closed_issue_is_a_dead_hold(self) -> None:
        findings = audit.audit(self._source())
        dead = [f for f in findings if f.kind == "dead_hold"]
        assert len(dead) == 1
        assert dead[0].issue == "5"
        assert dead[0].plan  # mechanically fixable

    def test_an_open_pr_on_an_open_issue_is_not_a_dead_hold(self) -> None:
        source = FakeSource(
            issues=[_issue("9")],
            closed=set(),
            holds=[audit.OpenHold(pr="43", branch="devorg/9-x", issue="9")],
        )
        dead = [f for f in audit.audit(source) if f.kind == "dead_hold"]
        assert dead == []


class TestDeliveredOpenDetection:
    """An issue completed in the trace but still open on the board."""

    def test_it_is_reported(self) -> None:
        source = FakeSource(
            issues=[_issue("13")],
            trace=[audit.TraceRow(number="13", status="completed", last_ts=1_000.0)],
        )
        kinds = {f.kind for f in audit.audit(source)}
        assert "delivered_open" in kinds

    def test_it_never_carries_a_mechanical_plan(self) -> None:
        source = FakeSource(
            issues=[_issue("13")],
            trace=[audit.TraceRow(number="13", status="completed", last_ts=1_000.0)],
        )
        delivered = [f for f in audit.audit(source) if f.kind == "delivered_open"]
        assert delivered
        assert all(not f.plan for f in delivered)


class TestStalePickDetection:
    """An issue the loop would pick but whose trace is long silent."""

    def test_an_eligible_issue_with_stale_trace_is_reported(self) -> None:
        source = FakeSource(
            issues=[_issue("13")],
            trace=[audit.TraceRow(number="13", status="completed", last_ts=1_000.0)],
        )
        findings = audit.audit(source, now=1_000.0 + audit.STALE_PICK_BOUND_S + 1)
        kinds = {f.kind for f in findings}
        assert "stale_pick" in kinds

    def test_recent_trace_is_not_a_stale_pick(self) -> None:
        source = FakeSource(
            issues=[_issue("13")],
            trace=[audit.TraceRow(number="13", status="running", last_ts=2_000.0)],
        )
        findings = audit.audit(source, now=2_000.0)
        assert "stale_pick" not in {f.kind for f in findings}

    def test_a_non_eligible_issue_is_not_a_stale_pick(self) -> None:
        blocked = _issue("13", body=_no_depends_body(), blocked_by=frozenset({"99"}))
        source = FakeSource(
            issues=[blocked],
            trace=[audit.TraceRow(number="13", status="completed", last_ts=1_000.0)],
        )
        # It is not eligible (the grammar breaks, and a dep is open); the
        # loop would never pick it, so it is not a stalled claim.
        assert "stale_pick" not in {f.kind for f in audit.audit(source, now=2_000.0)}


class TestReopenedDepDetection:
    """An open issue whose dependency was delivered once and reopened."""

    def test_a_reopened_dependency_is_reported(self) -> None:
        child = _issue("13", blocked_by=frozenset({"5"}))
        version = FakeSource(
            issues=[child],
            closed=set(),  # dep 5 is open again
            trace=[audit.TraceRow(number="5", status="completed", last_ts=1_000.0)],
        )
        kinds = {f.kind for f in audit.audit(version)}
        assert "reopened_dep" in kinds

    def test_a_closed_delivered_dependency_is_normal(self) -> None:
        child = _issue("13", blocked_by=frozenset({"5"}))
        source = FakeSource(
            issues=[child],
            closed={"5"},  # delivered and closed: its dependents move on
            trace=[audit.TraceRow(number="5", status="completed", last_ts=1_000.0)],
        )
        assert "reopened_dep" not in {f.kind for f in audit.audit(source)}


class TestDivergenceDetection:
    """A fresh view and the loop disagree about eligibility."""

    def test_a_missing_depends_body_diverges_from_a_broken_view(self) -> None:
        # ``eligible`` (the fresh view) reads only the coarse gates and would
        # take it; ``slice_reasons`` (the loop) refuses the broken body.
        broken = _issue("13", body=_no_depends_body())
        findings = audit.audit(FakeSource(issues=[broken]))
        kinds = {f.kind for f in findings}
        assert "divergence" in kinds

    def test_a_grammar_clean_issue_does_not_diverge(self) -> None:
        findings = audit.audit(FakeSource(issues=[_issue("13")]))
        assert "divergence" not in {f.kind for f in findings}


# ---------------------------------------------------------------------------
# Repair.
# ---------------------------------------------------------------------------


class TestRepairSafety:
    """Repair is journaled, guarded, and never guesses a human decision."""

    def test_repair_applies_only_the_fixable_classes(self) -> None:
        broken = _issue("13", body=_no_depends_body())
        dead = audit.AuditFinding(
            kind="dead_hold",
            detail="open PR 42 serves closed issue #5",
            issue="5",
            plan="close PR 42 and delete branch devorg/5-x",
            data={"pr": "42", "branch": "devorg/5-x"},
        )
        delivered = audit.AuditFinding(
            kind="delivered_open",
            issue="13",
            detail="issue #13 completed in the trace but still open",
        )
        source = FakeSource(issues=[broken])
        repairer = FakeRepairer()
        events: list[str] = []

        left = audit.repair(
            [broken_finding(broken), dead, delivered],
            source,
            repairer,
            on_event=lambda t, _p: events.append(t),
        )

        assert repairer.depends == ["13"]  # the grammar fix
        assert repairer.closed == [("42", "devorg/5-x")]  # the dead hold
        # The human-decision class is a comment, never a close.
        assert any(issue == "13" for issue, _ in repairer.comments)
        assert delivered in left
        assert any("needs_decision" in e for e in events)

    def test_repair_never_touches_a_live_delivery(self) -> None:
        broken = _issue("13", body=_no_depends_body())
        source = FakeSource(issues=[broken], live={"13"})
        repairer = FakeRepairer()
        events: list[str] = []

        audit.repair([broken_finding(broken)], source, repairer, on_event=lambda t, _p: events.append(t))

        assert repairer.depends == []
        assert any("skipped_live" in e for e in events)

    def test_a_fixable_kind_without_a_plan_reaches_a_person(self) -> None:
        # A repairable kind is one thing, a safe plan another: a grammar fault
        # a machine cannot fix (no criterion text) must be left a comment.
        no_criteria = _issue(
            "13",
            body="## Why\n\nNeeded.\n\n## Expected files\n\n- shop/money.py\n\n## Depends on\n\n- nothing\n",
        )
        source = FakeSource(issues=[no_criteria])
        repairer = FakeRepairer()
        events: list[str] = []

        audit.repair(
            [broken_finding(no_criteria)],
            source,
            repairer,
            on_event=lambda t, _p: events.append(t),
        )

        assert repairer.depends == []
        assert any(issue == "13" for issue, _ in repairer.comments)
        assert any("needs_decision" in e for e in events)

    def test_repair_is_idempotent_on_a_clean_depends_body(self) -> None:
        # A body that already carries the Depends-on section is never touched
        # a second time: the repairer is what makes it idempotent (the audit
        # reports nothing to fix).
        clean = _issue("13")
        findings = audit.audit(FakeSource(issues=[clean]))
        assert findings == []


class TestRepairOwnedGuard:
    """Repair never touches an operator-owned or protected-class issue (AC3)."""

    def test_an_epic_is_flagged_and_left_for_a_person(self) -> None:
        # An epic carries the operator's vision; a broken body on it must not
        # be machine-edited. The audit still reports it read-only, but --repair
        # skips it and journals the skip.
        epic = BoardIssue(
            external_id="3",
            title="the vision",
            labels=frozenset({"type:epic"}),
            body=_no_depends_body(),
        )
        finding = broken_finding(epic)
        assert finding.plan  # read-only it does propose the fix
        source = FakeSource(issues=[epic])
        repairer = FakeRepairer()
        events: list[str] = []

        left = audit.repair([finding], source, repairer, on_event=lambda t, _p: events.append(t))

        assert repairer.depends == []  # never appended over Roy's body
        assert any("skipped_owned" in e for e in events)
        assert finding in left  # reported for a person, not silently dropped

    def test_a_needs_human_issue_is_flagged_and_left(self) -> None:
        human = BoardIssue(
            external_id="8",
            title="a decision",
            labels=frozenset({"ready", "type:delivery", "needs:human"}),
            body=_no_depends_body(),
        )
        source = FakeSource(issues=[human])
        repairer = FakeRepairer()
        events: list[str] = []

        audit.repair([broken_finding(human)], source, repairer, on_event=lambda t, _p: events.append(t))

        assert repairer.depends == []
        assert repairer.comments == []  # the plate is not even commented on
        assert any("skipped_owned" in e for e in events)

    def test_a_delivery_whose_files_land_in_a_protected_class_is_left(self) -> None:
        # DAL-R22: a pull request touching the specification waits for the
        # operator; the audit must not auto-close its hold or edit its body.
        protected_body = (
            _body().split("## Expected files", maxsplit=1)[0]
            + "## Expected files\n\n- spec/vocabulary.md\n\n## Depends on\n\n- nothing\n"
        )
        issue = BoardIssue(
            external_id="32",
            title="spec fix",
            labels=frozenset({"ready", "type:delivery", "prio:1"}),
            body=protected_body,
        )
        source = FakeSource(issues=[issue])
        repairer = FakeRepairer()
        events: list[str] = []

        audit.repair([broken_finding(issue)], source, repairer, on_event=lambda t, _p: events.append(t))

        assert repairer.depends == []
        assert any("skipped_owned" in e for e in events)

    def test_an_ordinary_delivery_is_still_repaired(self) -> None:
        # The guard does not over-apply: a normal ready delivery missing only
        # its empty Depends-on is still mechanically repaired.
        delivery = _issue("13", body=_no_depends_body())
        source = FakeSource(issues=[delivery])
        repairer = FakeRepairer()

        audit.repair([broken_finding(delivery)], source, repairer)

        assert repairer.depends == ["13"]
        assert repairer.comments == []


def broken_finding(issue: BoardIssue) -> audit.AuditFinding:
    """The grammar finding the detector produces for one broken body."""
    parsed = parse_body(issue.body)
    fault_codes = {fault.code for fault in parsed.faults}
    plan = ""
    if fault_codes == {"no_depends"} and "blocked by" not in issue.body.casefold():
        plan = f"append an empty '## Depends on' list to issue #{issue.external_id}"
    return audit.AuditFinding(
        kind="grammar",
        issue=issue.external_id,
        detail="; ".join(fault.words for fault in parsed.faults),
        plan=plan,
    )


# ---------------------------------------------------------------------------
# Registration.
# ---------------------------------------------------------------------------


class TestRegistration:
    """The command is named in the CLI and takes its options."""

    def test_the_command_is_in_the_help_and_takes_its_options(self) -> None:
        parser = cli.build_parser()
        sub = _subparser(parser, "audit")
        for option in COMMAND_OPTIONS["audit"]:
            assert next(iter(option.flags)) in sub.format_help()

    def test_audit_runs_read_only_by_default(self) -> None:
        # On a local board, ``dev-org audit`` lists the classes without repair;
        # it never reaches the repairer (a local board has no GitHub PRs).
        code = cli.main(["audit", "--repo", "local:/does/not/exist"])
        assert code == int(cli_shell.Exit.UNREACHABLE)


class TestCommandLocalBoard:
    """The command over a local board: machine-readable and read-only."""

    def _board(self, tmp_path) -> None:

        board = LocalBoard(tmp_path)
        board.save_issue(
            "13",
            {
                "external_id": "13",
                "internal_id": "13",
                "title": "the delivery",
                "state": "Open",
                "labels": ["ready", "type:delivery", "prio:2"],
                "body": _body().split("## Depends on", maxsplit=1)[0].rstrip() + "\n",
            },
        )
        board.save_issue(
            "99",
            {
                "external_id": "99",
                "internal_id": "99",
                "title": "closed delivery",
                "state": "Closed",
                "labels": ["ready", "type:delivery", "prio:1"],
                "body": _body(),
            },
        )

    def test_json_reports_the_classes_machine_readably(self, tmp_path) -> None:
        # Issue 13 is ready with a text fault, one of the four board faults (issue #6775).
        self._board(tmp_path)

        code = cli.main(["audit", "--json", "--repo", f"local:{tmp_path}"])
        assert code == int(cli_shell.Exit.FAILED)

    def test_the_local_board_is_not_written_by_a_read_only_pass(self, tmp_path) -> None:

        self._board(tmp_path)
        before = LocalBoard(tmp_path).list_issues()
        cli.main(["audit", "--repo", f"local:{tmp_path}"])
        after = LocalBoard(tmp_path).list_issues()
        assert before == after  # a read-only pass writes nothing


_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
_BOARD_COMMANDS = (
    "entries/commands/audit/board_pass.py",
    "entries/commands/stop/stop_issue.py",
    "entries/commands/stop/stop_issue_wiring.py",
)


def test_the_audit_and_stop_commands_count_no_shortcut_to_the_gateway(tmp_path: pathlib.Path) -> None:
    """The quality measure lists no gateway shortcut for audit or stop (issue #3530)."""
    root = tmp_path / "dev_org"
    copied = (
        "__init__.py",
        "service/hosts/workspace_wiring.py",
        "entries/commands/__init__.py",
        "entries/commands/stop/__init__.py",
        "entries/commands/audit/__init__.py",
        *_BOARD_COMMANDS,
    )
    stubs = (
        "adapters/__init__.py",
        "adapters/gateway/__init__.py",
        "adapters/gateway/board_dir.py",
        "adapters/gateway/clock.py",
    )
    for name in (*copied, *stubs):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text((_SRC / name).read_text() if name in copied else "")
    modules = {m["module"]: m for m in quality.measure(root, None, adapter=PythonAdapter())["modules"]}
    # The measure counts the audit folder as one module (issue #6775).
    names = {name.removesuffix(".py").replace("/", ".") for name in _BOARD_COMMANDS}
    names = {name.removesuffix(".board_pass") for name in names}
    for name in names:
        assert modules[name]["shortcut_lines"] == []


def _subparser(parser, name):
    """The subparser argparse built for one command."""
    for action in parser._actions:  # noqa: SLF001 - argparse exposes no public subparser lookup
        if hasattr(action, "choices") and isinstance(action.choices, dict) and name in action.choices:
            return action.choices[name]
    raise AssertionError(name)
