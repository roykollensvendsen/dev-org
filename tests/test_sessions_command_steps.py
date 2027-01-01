"""What ``dev-org sessions`` prints and answers for each action (issue #2743).

The command hands out access tokens, so its exact words, its exit codes and
the privilege check that comes first are pinned through the real command line.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.run.sessions import session_registry
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import sessions
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens
from dev_org.service.loop import cli_errors

_TOKEN = "token-for-the-test"  # noqa: S105 - a stand-in, never a real credential


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> InMemoryStore:
    """One shared log for every call, with predictable session ids and token."""
    shared = InMemoryStore()
    ids = iter(("ses-1", "ses-2"))
    monkeypatch.setattr(durable_store, "open_store", lambda: shared)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(session_registry, "_new_id", lambda: next(ids))
    monkeypatch.setattr(issued_tokens, "issue", lambda *_args, **_fields: _TOKEN)
    return shared


def _run(capsys: pytest.CaptureFixture[str], *words: str) -> tuple[int, str, str]:
    """The exit code, stdout and stderr of one ``dev-org sessions`` call."""
    capsys.readouterr()
    code = cli.main(["sessions", *words])
    shown = capsys.readouterr()
    return code, shown.out, shown.err


@pytest.mark.usefixtures("store")
def test_each_action_prints_its_own_words(capsys: pytest.CaptureFixture[str]) -> None:
    """Every action answers with exit code 0 and exactly the text it always had."""
    registered = (
        "dev-org sessions: registered voice session ses-1\n"
        f"dev-org sessions: token (shown once, only its hash is kept): {_TOKEN}\n"
    )
    none = "dev-org sessions: no sessions for roy\n"
    revoked = "dev-org sessions: revoked ses-1\n"
    unknown = "dev-org sessions: no live session ses-9\n"
    rows = "  ses-1 voice revoked\n  ses-2 mcp live\n"

    assert _run(capsys, "list", "--actor", "roy") == (0, none, "")
    assert _run(capsys, "register", "--actor", "roy", "--client", "voice") == (0, registered, "")
    assert _run(capsys, "revoke", "--session", "ses-1") == (0, revoked, "")
    assert _run(capsys, "revoke", "--session", "ses-9") == (0, unknown, "")
    assert _run(capsys, "register", "--actor", "roy")[0] == 0
    assert _run(capsys, "list", "--actor", "roy") == (0, rows, "")

    warning = (
        'warning: "sessions --sessions-action revoke" is now "sessions revoke"; '
        "the old name ends with this generation\n"
    )
    old_way = _run(capsys, "--sessions-action", "revoke", "--session", "ses-2")
    assert old_way == (0, "dev-org sessions: revoked ses-2\n", warning)


def test_register_without_options_uses_the_owner_and_mcp(
    store: InMemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bare registration belongs to the first owner on the mcp client."""
    assert _run(capsys, "register")[0] == 0
    session = store.get_session("ses-1")
    assert session is not None
    kept = (session.actor_id, session.actor_type, session.client_type, session.role)
    assert kept == ("human-1", "human", "mcp", "owner")
    assert (session.organization_id, session.project_id) == ("o-1", "p-1")


def test_revoke_withdraws_both_the_session_and_its_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real token works until its session is revoked; then neither is live (issue #2756)."""
    shared = InMemoryStore()
    monkeypatch.setattr(durable_store, "open_store", lambda: shared)
    registry = session_registry.SessionRegistry(store=shared)

    code, out, _err = _run(capsys, "register", "--actor", "roy")
    token = out.rsplit(": ", 1)[1].strip()
    (session,) = registry.sessions_for("roy")
    assert (code, session.revoked, issued_tokens.valid(token, "session")) == (0, False, True)

    assert _run(capsys, "revoke", "--session", session.id)[0] == 0
    (session,) = registry.sessions_for("roy")
    assert (session.revoked, issued_tokens.valid(token, "session")) == (True, False)


@pytest.mark.parametrize("action", ["register", "revoke", "list"])
@pytest.mark.parametrize("refused", [True, False])
def test_the_privilege_check_runs_before_the_store_is_opened(
    monkeypatch: pytest.MonkeyPatch, action: str, *, refused: bool
) -> None:
    """The check always comes first, and a refusal means the store is never opened."""
    steps: list[str] = []

    def gate(command: str) -> None:
        steps.append(f"check {command}")
        if refused:
            message = "not here"
            raise cli_errors.not_allowed(message)

    def open_store() -> None:
        steps.append("open store")

    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", gate)
    monkeypatch.setattr(durable_store, "open_store", open_store)

    expected = (4, ["check sessions"]) if refused else (3, ["check sessions", "open store"])
    assert (cli.main(["sessions", action]), steps) == expected


def test_no_function_here_passes_complexity_ten() -> None:
    """Registering, revoking and listing stay apart, each simple enough to read (issue #2743)."""
    tree = ast.parse(pathlib.Path(sessions.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"sessions_cmd", "_register", "_revoke", "_list"} <= found.keys()
    assert {name: score for name, score in found.items() if score > 10} == {}
