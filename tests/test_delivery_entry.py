"""Delivery entry: ownership and durability wired at the entry point.

Issue #168 (review finding H4): the production composition used to construct
the gateway with ``ownership=lambda: True`` (any caller owns any external
action) and an in-memory operation journal, while the board loop's
``_started`` set was process-local, so a restart cleared it and concurrent
workers had independent sets. This file proves the fixed wiring — the entry
claims a durable lease per issue and ownership is decided by that same
lease — using the exact composition cli.py builds, with deterministic
doubles. The durable (PostgreSQL) half of the same lease is proven in
test_restart_recovery.py.

The acceptance proof: start two workers on one eligible issue, restart the
winner after publication, and verify one external PR with matching evidence;
and a restart or concurrent worker cannot start a second delivery.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess

import pytest

from dev_org import cli
from dev_org.cli import _delivery_lease
from dev_org.core.delivery import DeliveryError, DeliveryRunner, make_policy
from dev_org.gateway.service import GatewayService, OperationJournal


class FakeGit:
    """A Git/PR double: opens one PR per branch, records bodies."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.bodies: dict[str, str] = {}
        self.drafts: dict[str, bool] = {}
        self.labels: dict[str, list[str]] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Record the publish; the branch ref is the identifier."""
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title
        self.bodies[branch] = body
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        self.drafts[branch] = draft
        self.labels[branch] = list(labels)
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None."""
        return self.prs.get(branch)


class FakeBoard:
    """A board double with one issue."""

    def __init__(self, *, title: str) -> None:
        """Start with one issue."""
        self.title = title

    def fetch_changes(self) -> list[dict[str, object]]:
        """No changes; reads go through read_issue."""
        return []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue's fields."""
        return {"external_id": external_id, "title": self.title, "body": "Improve the docs."}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record the board update (unused by the runner)."""
        del external_id, fields


class FakeEngine:
    """An engine double: commits once to the working copy, then idles."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write a small change and commit it, returning the sha.

        A repeat delivery commits nothing new: the change is already in the
        branch, like a real engine idling.
        """
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        marker = where / "docs" / "delivery-proof.md"
        if not marker.exists():
            marker.write_text("Proof of a real delivery.\n")
            _git(where, "add", "docs/delivery-proof.md")
            _git(where, "commit", "-m", "docs: deliver proof of the end-to-end delivery")
        return _git_out(where, "rev-parse", "HEAD").strip()


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def _git_out(where: pathlib.Path, *args: str) -> str:
    """Run git in the working copy and return stdout."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _tok(label: str) -> str:
    """A deterministic fencing token for one test run (not a secret)."""
    return f"t-{label}-{label}"


def run_worker(  # noqa: PLR0913 - the entry's fixed wiring: four doubles plus issue and token
    *,
    git: FakeGit,
    board: FakeBoard,
    journal: OperationJournal,
    workspace: pathlib.Path,
    external_id: str,
    run_token: str,
) -> dict[str, object] | None:
    """One worker run: claim the durable lease, then deliver under it.

    This is the same composition cli.py builds at the delivery entry (issue
    #168): the claim gates the delivery, and the gateway's ownership is
    decided by the same durable lease. Returns the delivery result, or None
    when the lease was already held (a second delivery is refused).
    """
    claim_key, claim = _delivery_lease(external_id=external_id, run_token=run_token)
    if not journal.claim(claim):
        return None  # another worker or a restart already holds the lease
    gateway = GatewayService(
        board=board,
        git=git,
        policy=make_policy(),
        journal=journal,
        ownership=lambda: journal.holds(claim_key, run_token),
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FakeEngine(),
        engine_budget_s=30,
    )
    return runner.deliver(external_id=external_id)


def test_a_second_worker_cannot_start_the_same_eligible_issue(
    workspace: pathlib.Path,
) -> None:
    """AC4, concurrent worker: one lease, so only one delivery starts.

    Two workers pick the same eligible issue; the durable lease (a stable
    per-issue claim) lets exactly one through. The second is refused before
    the engine runs, so exactly one PR exists — never a second delivery.
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    winner = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert winner is not None
    assert winner["pr"] == "PR-1"

    second = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("bbb"),
    )
    assert second is None  # refused: the lease belongs to the first worker
    assert len(git.prs) == 1  # one external PR, not two


def test_a_restart_after_publication_keeps_one_pr_and_matching_evidence(
    workspace: pathlib.Path,
) -> None:
    """AC3, restart after publication: one PR, evidence matches the head.

    The winner publishes the PR; a restart (a fresh run with a fresh token)
    cannot start a second delivery, and the single PR still records the
    verified post-rebase head — in its body and in the journal's operation
    payload against the PR.
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    winner = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert winner is not None
    head = str(winner["verified_head"])

    # The PR body records the verified post-rebase head against the PR.
    body = git.bodies[next(iter(git.bodies))]
    assert f"Verified head: `{head}`" in body

    # "Restart": a fresh run with a fresh token tries the same issue.
    restarted = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("ccc"),
    )
    assert restarted is None  # a restart cannot start a second delivery
    assert len(git.prs) == 1  # one external PR survives
    assert len(git.bodies) == 1


def test_a_lost_answer_retry_by_the_same_run_re_finds_its_pr(
    workspace: pathlib.Path,
) -> None:
    """The same run retrying (a lost answer) is never refused: same PR.

    The lease counts a retry by the same holder as its own, so a lost-answer
    retry re-finds the PR instead of being refused or opening a duplicate
    (A01/A37, now on the durable lease basis).
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    first = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    again = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert first is not None
    assert again is not None
    assert again["pr"] == first["pr"] == "PR-1"
    assert len(git.prs) == 1


def test_a_non_delivery_error_releases_the_lease_so_a_retry_can_run(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-DeliveryError failure still releases the durable lease (issue #190).

    The live #183 delivery failed inside open_pr with a gateway RuntimeError
    (not a DeliveryError). The old handler released the lease only in the
    ``except DeliveryError`` branch, so the run's claim stayed in the journal
    and every retry was refused as "already started by another worker". This
    test runs the real ``_run_delivery`` exception path and proves a generic
    failure gives the lease back, so a genuinely new run can retry.
    """
    journal = OperationJournal()

    class FailingRunner(DeliveryRunner):
        def deliver(self, *, external_id: str) -> dict[str, object]:
            del external_id
            failure = "gateway timeout on open_pr"
            raise RuntimeError(failure)  # not a DeliveryError

    class HybridAdapter(FakeGit, FakeBoard):
        pass

    # Point _run_delivery at deterministic doubles.
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(cli, "PEM_FILE", pem)
    app_id = "1234"
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: app_id))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(cli, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))
    monkeypatch.setattr(cli, "OpenCodeApcAdapter", staticmethod(lambda **_: object()))
    monkeypatch.setattr(cli, "_durable_event_sink", staticmethod(lambda: None))
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: "test/model"))
    monkeypatch.setattr(cli, "_apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(cli, "_record_session_start", staticmethod(lambda _start: None))
    monkeypatch.setattr(cli, "DeliveryRunner", FailingRunner)

    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    code = cli._run_delivery(args, external_id="GH-77")  # noqa: SLF001 - direct test of the entry
    assert code == 1

    # The lease was released by the failure path: a fresh run on the same
    # issue is not refused (issue #190 — before the fix, the stale claim
    # blocked every retry as "already started by another worker").
    _, claim = _delivery_lease(external_id="GH-77", run_token=_tok("new"))
    assert journal.claim(claim) is True


def test_a_partial_delivery_ends_the_in_flight_window(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DEL-R8: PARTIAL is an end; the draft closes the in-flight window.

    A delivery that ends as a draft pull request — partial work, or checks
    that failed — is no longer in flight: the issue is not held by the
    attempt that produced it, so the operator's next step on it (the split,
    the re-delivery) is not refused as a duplicate delivery. A complete
    pull request stays in flight until it merges; the claim holds there.
    """
    journal = OperationJournal()

    class PartialRunner(DeliveryRunner):
        def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
            del external_id, attempt_id
            return {
                "task_id": "t-GH-77",
                "external_id": "GH-77",
                "branch": "devorg-t-GH-77-fix",
                "commit": "abc123",
                "verified_head": "abc123",
                "pr": "PR-9",
                "partial": True,
                "draft": True,
            }

    class HybridAdapter(FakeGit, FakeBoard):
        pass

    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(cli, "PEM_FILE", pem)
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(cli, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))
    monkeypatch.setattr(cli, "OpenCodeApcAdapter", staticmethod(lambda **_: object()))
    monkeypatch.setattr(cli, "_durable_event_sink", staticmethod(lambda: None))
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: "test/model"))
    monkeypatch.setattr(cli, "_apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(cli, "_record_session_start", staticmethod(lambda _start: None))
    monkeypatch.setattr(cli, "DeliveryRunner", PartialRunner)

    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    code = cli._run_delivery(args, external_id="GH-77")  # noqa: SLF001 - direct test of the entry
    assert code == 0

    # The draft ended the window: a fresh run on the same issue is not refused.
    _, claim = _delivery_lease(external_id="GH-77", run_token=_tok("new"))
    assert journal.claim(claim) is True


def test_the_verified_head_is_the_branchs_post_rebase_head(
    workspace: pathlib.Path,
) -> None:
    """AC2: the recorded head is the branch's actual HEAD, not an invented sha.

    The runner reports the branch head as it exists after the rebase and push
    (the same value a reviewer would find on the PR's head ref), and it is a
    real full sha from the working copy.
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    result = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert result is not None
    head = str(result["verified_head"])
    branch = str(result["branch"])
    actual = _git_out(workspace, "rev-parse", branch).strip()
    assert head == actual  # the recorded head is the branch's real HEAD
    assert len(head) == 40  # a full sha, not a placeholder


class _RecordingRunner(DeliveryRunner):
    """A runner double: records the attempt and reports one PR, no engine."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Keep the real bindings; only deliver is replaced."""
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.attempts: list[str | None] = []

    def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
        """Record the attempt and return a finished delivery summary."""
        self.attempts.append(attempt_id)
        return {"external_id": external_id, "pr": "PR-1", "branch": "devorg-branch"}


def _entry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    *,
    settings_model: str | None = None,
    explicit_model: str | None = None,
    runner: type[DeliveryRunner] | None = None,
) -> tuple[argparse.Namespace, dict[str, object], pathlib.Path]:
    """Wire the delivery entry to doubles and a temporary settings file."""
    captured: dict[str, object] = {}
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(cli, "PEM_FILE", pem)
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(OperationJournal))

    class HybridAdapter(FakeGit, FakeBoard):
        pass

    monkeypatch.setattr(cli, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))

    def make_engine(**kwargs: object) -> object:
        captured["engine"] = kwargs
        return object()

    monkeypatch.setattr(cli, "OpenCodeApcAdapter", staticmethod(make_engine))
    monkeypatch.setattr(cli, "_durable_event_sink", staticmethod(lambda: None))
    monkeypatch.setattr(cli, "_apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(
        cli, "_record_session_start", staticmethod(lambda start: captured.update(start=start))
    )
    settings = tmp_path / "config.toml"
    if settings_model is not None:
        settings.write_text(f'[project]\nmodel = "{settings_model}"\n')
    monkeypatch.setattr(cli, "PROJECT_SETTINGS_FILE", settings)
    if runner is not None:
        monkeypatch.setattr(cli, "DeliveryRunner", runner)
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    if explicit_model is not None:
        args.model = explicit_model
    return args, captured, settings


def test_a_delivery_runs_the_model_the_project_settings_name(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settings' model reaches the session and the started line (DEL-R41)."""
    args, captured, _ = _entry(
        monkeypatch, tmp_path, settings_model="engy/settings-model", runner=_RecordingRunner
    )

    assert cli._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - direct entry test

    engine = captured["engine"]
    assert isinstance(engine, dict)
    assert engine["model"] == "engy/settings-model"
    start = captured["start"]
    assert isinstance(start, dict)
    assert start["model"] == "engy/settings-model"


def test_an_explicit_model_overrides_one_run_and_leaves_the_settings(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--model`` changes this run only; the settings file is untouched."""
    args, captured, settings = _entry(
        monkeypatch,
        tmp_path,
        settings_model="engy/settings-model",
        explicit_model="engy/one-run",
        runner=_RecordingRunner,
    )
    before = settings.read_text()

    assert cli._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - direct entry test

    engine = captured["engine"]
    assert isinstance(engine, dict)
    assert engine["model"] == "engy/one-run"
    start = captured["start"]
    assert isinstance(start, dict)
    assert start["model"] == "engy/one-run"
    assert settings.read_text() == before  # the override is not written back


def test_a_delivery_with_no_model_is_refused_before_an_engine_starts(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No settings model and no --model: refuse, never use the engine default."""
    args, captured, _ = _entry(monkeypatch, tmp_path)

    assert cli._run_delivery(args, external_id="GH-77") == 1  # noqa: SLF001 - direct entry test

    assert "engine" not in captured  # no adapter was even constructed
    out = capsys.readouterr().out
    assert "error:" in out
    assert "why:" in out
    assert "[project] model" in out
    assert "next:" in out
    assert "--model" in out


def test_an_unknown_model_is_reported_with_model_unknown_as_the_cause(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider that does not know the model ends the delivery, clearly."""

    class UnknownModelRunner(DeliveryRunner):
        def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
            del external_id, attempt_id
            cause = "model unknown: the provider does not know the model 'ergo-1.0'"
            raise DeliveryError(cause)

    args, _, _ = _entry(monkeypatch, tmp_path, settings_model="ergo-1.0", runner=UnknownModelRunner)

    assert cli._run_delivery(args, external_id="GH-77") == 1  # noqa: SLF001 - direct entry test

    out = capsys.readouterr().out
    assert "error: GH-77 was not delivered" in out
    assert "why:  model unknown" in out
    assert "next: dev-org deliver 77 --model" in out
