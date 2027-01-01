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
import json
import pathlib
import subprocess

import pytest

from dev_org import cli
from dev_org.adapters.gateway.service import GatewayService, OperationJournal
from dev_org.core.delivery.attempts.delivery_upkeep import checkout
from dev_org.core.delivery.failures.provider_refusal import ProviderRefusedError, unknown_model
from dev_org.core.delivery.steps import delivery as _delivery
from dev_org.core.delivery.steps.delivery import (
    DeliveryError,
    DeliveryRefusedError,
    DeliveryRunner,
    make_policy,
)
from dev_org.foundation.state import forms
from dev_org.foundation.state.models import Attempt
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, engine_facts
from dev_org.service.delivery.attempts.dispatch import _delivery_lease
from dev_org.service.hosts import board_wiring
from dev_org.service.journal.sinks import records as sinks_records
from dev_org.service.loop import service


def _run_delivery_exit(args: argparse.Namespace, *, external_id: str) -> int:
    """Run the delivery entry the way the one-shot command does (t-GH-615).

    The entry raises :class:`DeliveryRefusedError` for a refusal an operator can
    act on, so the full diagnosis (error/why/next) travels to the caller; the
    one-shot ``dev-org deliver`` command surfaces it by printing and journaling
    and returning 1. This helper mirrors that boundary so the entry tests pin
    the command's exit code and output without re-entering the whole CLI.
    """
    try:
        return cli._run_delivery(args, external_id=external_id)  # noqa: SLF001 - direct entry test
    except DeliveryRefusedError as refusal:
        # The one-shot command surfaces the journaled refusal and returns 1.
        return delivery_wiring.refused_exit(refusal)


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

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Rewrite a PR's text, as a passing retry does to its kept draft (#1158)."""
        for branch, number in self.prs.items():
            if number == pr:
                self.bodies[branch] = body

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Take the draft labels off, as a passing retry does (#1158)."""
        for branch, number in self.prs.items():
            if number == pr:
                self.labels[branch] = [label for label in self.labels.get(branch, []) if label not in labels]

    def mark_pr_ready(self, pr: str) -> None:
        """Turn a kept draft ready, as a passing retry does (#1158)."""
        for branch, number in self.prs.items():
            if number == pr:
                self.drafts[branch] = False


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
            _git(where, "commit", "-m", "docs: Prove the end-to-end delivery")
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
    assert f"head {head}." in body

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
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    # The entry also needs a present engine platform key before it will reach
    # the runner (t-GH-436); the model is "test/model", so its key is TEST_API_KEY.
    keys = tmp_path / "keys.env"
    keys.write_text("TEST_API_KEY=sk-test\n", encoding="utf-8")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)
    app_id = "1234"
    monkeypatch.setattr(settings, "read_key", staticmethod(lambda _name: app_id))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(board_wiring, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))
    monkeypatch.setattr(engine_facts, "opencode_adapter", lambda: lambda **_: object())
    monkeypatch.setattr(sinks_records, "durable_event_sink", lambda: None)
    monkeypatch.setattr(settings, "engine_model", lambda: "test/model")
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(delivery_wiring, "record_session_start", staticmethod(lambda _start: None))
    monkeypatch.setattr(delivery_wiring, "DeliveryRunner", FailingRunner)

    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    code = cli._run_delivery(args, external_id="GH-77")  # noqa: SLF001 - direct test of the entry
    assert code == 1

    # The lease was released by the failure path: a fresh run on the same
    # issue is not refused (issue #190 — before the fix, the stale claim
    # blocked every retry as "already started by another worker").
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


def _entry(  # noqa: PLR0913 - the entry's fixed doubles plus settings: model, override, runner, keys
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    *,
    settings_model: str | None = None,
    explicit_model: str | None = None,
    runner: type[DeliveryRunner] | None = None,
    keys_content: str | None = "ENGY_API_KEY=sk-engy-settings",
) -> tuple[argparse.Namespace, dict[str, object], pathlib.Path]:
    """Wire the delivery entry to doubles and temporary settings files."""
    captured: dict[str, object] = {}
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    monkeypatch.setattr(settings, "read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(OperationJournal))
    # The engine platform key comes from dev-org's own keys.env (t-GH-436), so
    # point the entry at a temporary one. The default carries the settings'
    # key so the model-delivery tests keep running; a test that checks the
    # refusal passes its own keys.env without it.
    keys = tmp_path / "keys.env"
    keys.write_text(keys_content or "", encoding="utf-8")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)

    class HybridAdapter(FakeGit, FakeBoard):
        pass

    monkeypatch.setattr(board_wiring, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))

    def make_engine(**kwargs: object) -> object:
        captured["engine"] = kwargs
        return object()

    monkeypatch.setattr(engine_facts, "opencode_adapter", lambda: make_engine)
    monkeypatch.setattr(sinks_records, "durable_event_sink", lambda: None)
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(
        delivery_wiring, "record_session_start", staticmethod(lambda start: captured.update(start=start))
    )
    settings_file = tmp_path / "config.toml"
    if settings_model is not None:
        settings_file.write_text(f'[project]\nmodel = "{settings_model}"\n')
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", settings_file)
    if runner is not None:
        monkeypatch.setattr(delivery_wiring, "DeliveryRunner", runner)
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    if explicit_model is not None:
        args.model = explicit_model
    return args, captured, settings_file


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

    assert _run_delivery_exit(args, external_id="GH-77") == 1  # the command's exit code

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
        def deliver(
            self, *, external_id: str, attempt_id: str | None = None, attempt_number: int | None = None
        ) -> dict[str, object]:
            del external_id, attempt_id, attempt_number
            raise ProviderRefusedError(unknown_model("the provider does not know the model 'ergo-1.0'"))

    args, _, _ = _entry(
        monkeypatch,
        tmp_path,
        settings_model="ergo/ergo-1.0",
        runner=UnknownModelRunner,
        keys_content="ERGO_API_KEY=sk-ergo",
    )

    assert cli._run_delivery(args, external_id="GH-77") == 1  # noqa: SLF001 - direct entry test

    out = capsys.readouterr().out
    assert "error: GH-77 was not delivered" in out
    assert "why:  model unknown" in out
    assert "next: dev-org deliver 77 --model" in out


# The engine platform key comes from the settings, never the ambient environment
# ---------------------------------------------------------------------------


def test_a_delivery_passes_the_settings_engine_key_to_the_session(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The session carries the settings' engine key (t-GH-436, ADR-DEV-039).

    The delivery's engine adapter is built with ``engine_env`` holding the
    platform key named by the settings model's provider, so the spawned
    session authenticates with the project's own key — not with opencode's
    auth.json or an ambient credential.
    """
    args, captured, _ = _entry(
        monkeypatch,
        tmp_path,
        settings_model="engy/settings-model",
        runner=_RecordingRunner,
        keys_content="ENGY_API_KEY=sk-engy-here",
    )

    assert cli._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - direct entry test

    engine = captured["engine"]
    assert isinstance(engine, dict)
    assert engine["engine_env"] == {"ENGY_API_KEY": "sk-engy-here"}


def test_a_foreign_ambient_openai_key_still_uses_the_settings_engine_key(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A foreign ambient OPENAI_API_KEY never displaces the settings' key.

    The 4.-5.12. night's failure was the engine authenticating with an
    OPENAI_API_KEY from the supervising environment. The session's env is
    built from the settings' key only, so even with a foreign OPENAI_API_KEY
    present the delivery still uses the settings' key (t-GH-436).
    """
    monkeypatch.setenv("OPENAI_API_KEY", "sk-foreign-ambient")
    args, captured, _ = _entry(
        monkeypatch,
        tmp_path,
        settings_model="engy/settings-model",
        runner=_RecordingRunner,
        keys_content="ENGY_API_KEY=sk-engy-settings",
    )

    assert cli._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - direct entry test

    engine = captured["engine"]
    assert isinstance(engine, dict)
    assert engine["engine_env"] == {"ENGY_API_KEY": "sk-engy-settings"}
    assert "OPENAI_API_KEY" not in engine["engine_env"]


def test_a_delivery_with_no_engine_key_is_refused_before_an_engine_starts(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No engine platform key: refuse with one clear error, before any engine.

    The missing-key failure used to appear only at the first engine session
    of a delivery. Now the entry refuses up front, names the key and its
    file, and constructs no adapter (the 4.-5.12. silent-ambient-fallback
    mode is a clear refusal, t-GH-436).
    """
    args, captured, _ = _entry(
        monkeypatch,
        tmp_path,
        settings_model="engy/settings-model",
        keys_content="GITHUB_APP_ID=1234",  # no ENGY_API_KEY line
    )

    assert _run_delivery_exit(args, external_id="GH-77") == 1  # the command's exit code

    assert "engine" not in captured  # no adapter was constructed
    out = capsys.readouterr().out
    assert "error: GH-77 was not delivered" in out
    assert "no engine key is set" in out
    assert "ENGY_API_KEY" in out
    assert "keys.env" in out
    assert "next:" in out


def test_a_delivery_with_a_provider_less_model_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A model with no provider names no engine key, so the delivery refuses.

    A DEL-E16-style ``model = "deepseek-v4-flash"`` names no platform; the
    entry refuses rather than silently running on whatever ambient credential
    exists (t-GH-436).
    """
    args, captured, _ = _entry(monkeypatch, tmp_path, settings_model="deepseek-v4-flash")

    assert _run_delivery_exit(args, external_id="GH-77") == 1  # the command's exit code

    assert "engine" not in captured
    out = capsys.readouterr().out
    assert "no engine platform" in out
    assert "deepseek-v4-flash" in out


# t-GH-848: a delivery recreates the shared checkout when it is gone, keeps
# it in the state folder, and writes an early end's reason to the trace.
# ---------------------------------------------------------------------------


def _repo(path: pathlib.Path) -> pathlib.Path:
    """A git repository with one commit on main, to clone a checkout from."""
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "test@dev-org.local")
    _git(path, "config", "user.name", "dev-org test")
    (path / "docs").mkdir(exist_ok=True)
    (path / "docs" / "README.md").write_text("Docs root.\n")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "init")
    return path


def test_the_shared_checkout_default_lies_in_the_state_folder() -> None:
    """AC3: the shared checkout is the state folder's clone, never /tmp.

    The delivery checkout used to default to a folder under /tmp; a clean-up
    of /tmp removed it on 14 December and every delivery ended before its
    engine started. The default now follows the repository-clones folder of
    DEL-R28 (``state_dir()/repos/dev-org``), which a clean-up or a reboot
    does not touch.
    """
    workspace = checkout.default_workspace()
    assert workspace == forms.repos_dir() / "dev-org"
    assert workspace.is_relative_to(forms.state_dir())


def test_a_missing_shared_checkout_is_cloned_again_and_the_trace_says_so(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: a delivery with no named workspace clones its shared checkout again.

    The default checkout is gone; the entry clones it from the repository
    before the engine runs, the delivery goes on, and a ``loop``-shaped trace
    event records that the checkout was recreated, so ``follow`` shows the
    repair.
    """
    source = _repo(tmp_path / "source")
    args, _, _ = _entry(
        monkeypatch,
        tmp_path,
        runner=_RecordingRunner,
        settings_model="engy/settings-model",
        keys_content="ENGY_API_KEY=sk-engy",
    )
    args.workspace = None  # the entry's own shared checkout, not a caller's
    monkeypatch.setattr(delivery_wiring, "delivery_clone_remote", lambda _repo: str(source))
    # The suite may run inside a sandbox with DEVORG_STATE_DIR set; the default
    # checkout must resolve under this test's own folder, fresh and missing.
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)

    target = checkout.default_workspace()
    assert not target.exists()  # the checkout is gone before the delivery

    assert cli._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - entry test

    _git(target, "rev-parse", "--git-dir")  # the checkout is a real git clone now
    records = [json.loads(line) for line in (service.CONFIG_DIR / "follow.jsonl").read_text().splitlines()]
    recreated = [r for r in records if r["event_type"] == "delivery.checkout_recreated"]
    assert recreated, "the delivery must write that it recreated the checkout"
    assert str(recreated[-1]["payload"]["workspace"]) == str(target)


def test_a_healthy_shared_checkout_is_not_recloned(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A present git checkout is used as it is; no repair event is written."""
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    source = _repo(tmp_path / "source")
    other = _repo(tmp_path / "other")
    target = checkout.default_workspace()
    _delivery.ensure_delivery_workspace(target, remote=str(source))  # a healthy clone already

    args, _, _ = _entry(
        monkeypatch,
        tmp_path,
        runner=_RecordingRunner,
        settings_model="engy/settings-model",
        keys_content="ENGY_API_KEY=sk-engy",
    )
    args.workspace = None
    # If the entry wrongly recloned, it would clone from ``other`` (a marker).
    monkeypatch.setattr(delivery_wiring, "delivery_clone_remote", lambda _repo: str(other))

    assert cli._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - entry test

    assert _git_out(target, "remote", "get-url", "origin").strip().endswith("source")
    trace = service.CONFIG_DIR / "follow.jsonl"
    records = [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
    assert not any(r["event_type"] == "delivery.checkout_recreated" for r in records)


def test_ensure_delivery_workspace_clones_a_missing_checkout(tmp_path: pathlib.Path) -> None:
    """The core repair: a missing checkout is cloned from the repository."""
    source = _repo(tmp_path / "source")
    target = tmp_path / "nested" / "checkout"

    made = _delivery.ensure_delivery_workspace(target, remote=str(source))

    assert made is True
    _git(target, "rev-parse", "--git-dir")
    assert _git_out(target, "log", "--format=%s", "-1").strip() == "init"


def test_ensure_delivery_workspace_keeps_a_healthy_checkout(tmp_path: pathlib.Path) -> None:
    """The core repair reports no work when the checkout is already a clone."""
    source = _repo(tmp_path / "source")
    target = tmp_path / "checkout"
    _delivery.ensure_delivery_workspace(target, remote=str(source))

    made = _delivery.ensure_delivery_workspace(target, remote=str(source))

    assert made is False


def test_ensure_delivery_workspace_moves_a_broken_checkout_aside_and_clones(
    tmp_path: pathlib.Path,
) -> None:
    """AC1 broken: a folder that is not a git repository is moved aside, never deleted."""
    source = _repo(tmp_path / "source")
    target = tmp_path / "checkout"
    target.mkdir()
    (target / "junk.txt").write_text("leftover, not a git repo\n")

    made = _delivery.ensure_delivery_workspace(target, remote=str(source))

    assert made is True
    _git(target, "rev-parse", "--git-dir")  # a fresh clone took its place
    moved = [p for p in tmp_path.iterdir() if p.name.startswith("checkout.broken-")]
    assert len(moved) == 1  # the broken folder survived, beside the fresh clone
    assert (moved[0] / "junk.txt").read_text() == "leftover, not a git repo\n"


def test_a_clone_failure_of_the_shared_checkout_journals_the_reason(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: a delivery that cannot recreate its checkout ends with its reason traced.

    When the clone itself fails (the source is unreachable), the delivery ends
    before the engine starts; the entry journals the cause as a
    ``delivery.ended`` event (t-GH-851) so follow, status and health show it,
    instead of the cause living only on a stdout log the watch rotates away.
    """
    args, _, _ = _entry(
        monkeypatch,
        tmp_path,
        runner=_RecordingRunner,
        settings_model="engy/settings-model",
        keys_content="ENGY_API_KEY=sk-engy",
    )
    args.workspace = None
    monkeypatch.setattr(
        delivery_wiring, "delivery_clone_remote", lambda _repo: str(tmp_path / "no-such-source")
    )
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)

    assert cli._run_delivery(args, external_id="GH-77") == 1  # noqa: SLF001 - entry test

    records = [json.loads(line) for line in (service.CONFIG_DIR / "follow.jsonl").read_text().splitlines()]
    ended = [r for r in records if r["event_type"] == "delivery.ended"]
    assert ended, "a delivery that ends before the engine must journal its reason"
    assert "cannot be cloned" in ended[-1]["payload"]["reason"]
    assert ended[-1]["task_id"] == "t-GH-77"
    assert ended[-1]["payload"]["pr"] is None  # no pull request was opened


def test_a_delivery_failure_before_a_pr_journals_its_reason(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: a runner failure before any PR is written to the trace.

    The delivery's engine work failed; the entry ends it with its cause in the
    trace as ``loop.failed``, so the reason survives the delivery process's
    stdout log.
    """

    class BrokenRunner(DeliveryRunner):
        def deliver(
            self, *, external_id: str, attempt_id: str | None = None, attempt_number: int | None = None
        ) -> dict[str, object]:
            # The real runner writes its one ``delivery.ended`` before it gives
            # up; this stub mirrors that contract so the entry's trace reflects
            # what a real failed delivery leaves behind (t-GH-851).
            del attempt_number
            message = "the engine could not deliver: a test failure"
            self._emit_delivery_ended(
                external_id,
                reason=message,
                step="work",
                pr=None,
                attempt=Attempt(id=attempt_id or "a-stub", task_id=f"t-{external_id}"),
            )
            raise DeliveryError(message)

    args, _, _ = _entry(
        monkeypatch,
        tmp_path,
        settings_model="engy/settings-model",
        runner=BrokenRunner,
        keys_content="ENGY_API_KEY=sk-engy",
    )

    assert cli._run_delivery(args, external_id="GH-77") == 1  # noqa: SLF001 - entry test

    records = [json.loads(line) for line in (service.CONFIG_DIR / "follow.jsonl").read_text().splitlines()]
    ended = [r for r in records if r["event_type"] == "delivery.ended"]
    assert ended
    assert "engine could not deliver" in ended[-1]["payload"]["reason"]
    assert ended[-1]["payload"]["pr"] is None


def _run_with_result(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, journal: OperationJournal, *, draft: bool
) -> int:
    """Run the real ``_run_delivery`` with a runner that opens a PR, draft or not."""

    class OpeningRunner(DeliveryRunner):
        def deliver(self, **_: object) -> dict[str, object]:
            return {"external_id": "GH-78", "pr": "PR-9", "branch": "devorg/78-x", "draft": draft}

    class HybridAdapter(FakeGit, FakeBoard):
        pass

    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    keys = tmp_path / "keys.env"
    keys.write_text("TEST_API_KEY=sk-test\n", encoding="utf-8")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)
    monkeypatch.setattr(settings, "read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(board_wiring, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))
    monkeypatch.setattr(engine_facts, "opencode_adapter", lambda: lambda **_: object())
    monkeypatch.setattr(sinks_records, "durable_event_sink", lambda: None)
    monkeypatch.setattr(settings, "engine_model", lambda: "test/model")
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(delivery_wiring, "record_session_start", staticmethod(lambda _start: None))
    monkeypatch.setattr(delivery_wiring, "DeliveryRunner", OpeningRunner)
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    return cli._run_delivery(args, external_id="GH-78")  # noqa: SLF001 - direct test of the entry


def test_an_unfinished_draft_gives_the_lease_back_for_the_next_attempt(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivery that ends as a draft releases its claim (t-GH-950).

    On 15 December the next attempt at #868 and #778 was refused for an hour as
    "already started by another worker": the closed draft's own claim.
    """
    journal = OperationJournal()
    assert _run_with_result(tmp_path, monkeypatch, journal, draft=True) == 0
    _, claim = _delivery_lease(external_id="GH-78", run_token=_tok("next"))
    assert journal.claim(claim) is True


def test_a_finished_pull_request_gives_the_lease_back(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ready pull request gives the claim back too, so a red CI run can go to its engine (issue #3579)."""
    journal = OperationJournal()
    assert _run_with_result(tmp_path, monkeypatch, journal, draft=False) == 0
    _, claim = _delivery_lease(external_id="GH-78", run_token=_tok("next"))
    assert journal.claim(claim) is True
