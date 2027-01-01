"""Tests for the state layer's least-covered parts (issue #2433).

Every test that writes a file points ``forms.state_dir()`` at ``tmp_path``
first, so nothing here reaches the operator's own state folder.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from dev_org.foundation.state import backup, forms
from dev_org.foundation.state.messages import Message, MessageInbox
from dev_org.foundation.state.operation_journal import PostgresOperationJournal


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The state folder, moved into the test's throwaway folder."""
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(tmp_path / "state"))
    monkeypatch.setenv(forms.CONFIG_DIR_ENV, str(tmp_path / "config"))
    assert forms.state_dir() == tmp_path / "state"
    return forms.state_dir()


def _message(message_id: str = "m1", recipient: str = "worker") -> Message:
    return Message(
        message_id=message_id, sender="lead", recipient=recipient, task_id="t1", kind="question", payload="hi"
    )


def test_a_message_goes_from_queued_to_processed_once() -> None:
    inbox = MessageInbox()
    inbox.submit(_message())
    inbox.submit(_message())  # a duplicate is one logical message
    assert inbox.deliver("m1") is not None
    assert inbox.deliver("m1") is not None  # duplicate delivery
    assert inbox.receive("m1", recipient="worker") is not None
    assert inbox.process("m1") is not None
    assert inbox.process("m1") is not None  # already processed
    assert inbox.receive("m1", recipient="worker") is not None
    assert inbox.deliver("m1") is None
    assert inbox.states("m1") == ["queued", "available", "received", "processed"]
    assert inbox.pending_for("t1") == []


def test_a_wrong_recipient_or_unknown_message_gets_nothing() -> None:
    inbox = MessageInbox()
    inbox.submit(_message())
    assert inbox.receive("m1", recipient="someone-else") is None
    assert inbox.receive("missing", recipient="worker") is None
    assert inbox.deliver("missing") is None
    assert inbox.process("missing") is None
    assert inbox.process("m1") is None  # still queued, never delivered
    assert inbox.states("m1") == ["queued", "rejected"]
    assert [m.message_id for m in inbox.pending_for("t1")] == ["m1"]


def test_an_expired_message_is_never_received() -> None:
    inbox = MessageInbox()
    inbox.submit(_message())
    inbox.expire("missing")
    inbox.expire("m1")
    assert inbox.receive("m1", recipient="worker") is None
    assert inbox.pending_for("t1") == []
    assert inbox.states("m1") == ["queued", "expired"]


def test_the_two_folders_follow_their_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (forms.STATE_DIR_ENV, forms.CONFIG_DIR_ENV, "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert forms.state_dir() == tmp_path / ".local" / "state" / "dev-org"
    assert forms.config_dir() == tmp_path / ".config" / "dev-org"
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xs"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xc"))
    assert forms.state_dir() == tmp_path / "xs" / "dev-org"
    assert forms.config_dir() == tmp_path / "xc" / "dev-org"
    monkeypatch.setenv("HOME", "")
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert forms.state_dir() == Path(".local") / "state" / "dev-org"
    assert forms.config_dir() == Path(".config") / "dev-org"


def test_every_named_path_lives_under_the_state_folder(state: Path) -> None:
    paths = [
        forms.loop_lock_path(),
        forms.waiting_on_ci_path(),
        forms.ci_hold_path(),
        forms.loop_stop_path(),
        forms.loop_draining_path(),
        forms.loop_exit_path(),
        forms.claims_dir(),
        forms.attempt_record_dir("a1"),
        forms.log_dir(),
        forms.work_dir(),
        forms.repos_dir(),
        forms.quality_checkout_dir(),
        forms.quality_lock_file(),
        forms.workspace_sweep_lock_file(),
        forms.learning_lock_file(),
        forms.diagnosis_lock_file(),
        forms.diagnosis_work_dir(),
        forms.scratch_dir(),
        forms.attempt_tmp_dir(),
        forms.api_socket_path(),
    ]
    assert all(path.is_relative_to(state) for path in paths)
    assert forms.store_dsn_path().parent == forms.config_dir()
    assert forms.legacy_worktrees_dir().name == "worktrees"


def test_a_check_sandbox_moves_both_xdg_folders(state: Path) -> None:
    workspace = state / "attempt"
    env = forms.check_sandbox(workspace)
    sandbox = workspace / forms.SANDBOX_DIRNAME
    assert env["XDG_STATE_HOME"] == str(sandbox / "xdg" / "state")
    assert env[forms.STATE_DIR_ENV] == str(sandbox / "state")
    assert (sandbox / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert forms.check_sandbox(workspace) == env  # a second call keeps the folder


@pytest.mark.usefixtures("state")
def test_a_folder_size_counts_its_files() -> None:
    folder = forms.scratch_dir()
    (folder / "deep").mkdir(parents=True)
    (folder / "a.txt").write_bytes(b"abc")
    (folder / "deep" / "b.txt").write_bytes(b"12345")
    (folder / "link").symlink_to(folder / "a.txt")
    assert forms.dir_size(folder) == 8
    assert forms.branch(12, "Two  decimal-prices!") == "devorg/12-two-decimalprices"


class _FakeJournalStore:
    """The journal surface of the PostgreSQL store, kept in a dict."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, object]] = {}

    def save_operation(self, operation: dict[str, object]) -> None:
        self.rows[str(operation["operation_key"])] = operation

    def get_operation(self, key: str) -> dict[str, object] | None:
        return self.rows.get(key)

    def operations_of(self, kind: str) -> list[dict[str, object]]:
        return [row for row in self.rows.values() if row.get("operation") == kind]

    def try_claim_operation(self, operation: dict[str, object]) -> bool:
        key = str(operation["operation_key"])
        held = self.rows.get(key)
        if held is not None and held.get("token") != operation.get("token"):
            return False
        self.rows[key] = operation
        return True

    def reserve_within_cap(
        self, operation: dict[str, object], *, cap: Decimal
    ) -> tuple[dict[str, object], Decimal]:
        self.save_operation(operation)
        return operation, cap

    def release_operation(self, key: str) -> None:
        self.rows.pop(key, None)


def test_the_durable_journal_records_claims_and_releases() -> None:
    store = _FakeJournalStore()
    journal = PostgresOperationJournal(store=store)  # type: ignore[arg-type]
    journal.record({"operation_key": "k1", "operation": "comment"})
    assert journal.get("k1") == {"operation_key": "k1", "operation": "comment"}
    assert journal.recorded("comment") == [{"operation_key": "k1", "operation": "comment"}]
    assert journal.claim({"operation_key": "k2", "token": "a"})
    assert not journal.claim({"operation_key": "k2", "token": "b"})
    assert journal.holds("k2", "a")
    assert not journal.holds("k2", "b")
    assert journal.reserve_within_cap({"operation_key": "k3"}, cap=Decimal(5)) == (
        {"operation_key": "k3"},
        Decimal(5),
    )
    journal.release("k2")
    assert not journal.holds("k2", "a")


def test_a_password_file_keeps_the_password_off_the_command_line(state: Path) -> None:
    service = backup.BackupService(dump_bin="pg_dump", restore_bin="pg_restore")
    dsn = "host=db port=5432 dbname=devorg user=me password=secret"  # fixture-password
    assert service.pgpass_entry("host=db dbname=devorg") == ""
    assert service.write_pgpass(dsn="host=db dbname=devorg", path=state / "none") is None
    state.mkdir(parents=True)
    written = service.write_pgpass(dsn=dsn, path=state / "pgpass")
    assert written == str(state / "pgpass")
    assert (state / "pgpass").read_text(encoding="utf-8") == "db:5432:devorg:me:secret\n"
    assert (state / "pgpass").stat().st_mode & 0o777 == 0o600


def test_a_backup_without_pg_dump_names_the_reason(tmp_path: Path) -> None:
    service = backup.BackupService(dump_bin="", restore_bin="")
    with pytest.raises(backup.BackupError, match="pg_dump is not installed"):
        service.backup(dsn="dbname=x", path=tmp_path / "dump")
