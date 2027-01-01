"""An engine never runs in the operator's Python environment (issue #1311).

On 16 December every engine began with the operator's ``VIRTUAL_ENV`` and its
``.venv/bin`` first on ``PATH``. These tests build the environment each engine
adapter hands its engine while the operator's environment is active, and check
that none of it reaches the engine, that the attempt's own ``.venv/bin`` leads,
and that the brief tells the engine how to run Python in its attempt.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.brief import MECHANICAL_FAULTS_RULE
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.credential_guard import RefusalCounter
from dev_org.adapters.agents.python_env import engine_path
from dev_org.core.delivery.steps.delivery import self_review_step
from dev_org.core.delivery.workspace.processes import CHECK_ENV
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV

if TYPE_CHECKING:
    from pathlib import Path


def _inner(owner: object, name: str) -> Any:
    """Reach one internal part on purpose: the environment an engine is spawned with."""
    return getattr(owner, name)


@pytest.fixture
def operator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An operator checkout with its own active ``.venv``, first on ``PATH``."""
    checkout = tmp_path / "dev-org-natt"
    (checkout / ".venv" / "bin").mkdir(parents=True)
    (checkout / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    monkeypatch.setenv("VIRTUAL_ENV", str(checkout / ".venv"))
    monkeypatch.setenv(
        "PATH", os.pathsep.join([str(checkout / ".venv" / "bin"), str(checkout / "scripts"), "/usr/bin"])
    )
    return checkout


@pytest.fixture
def attempt(tmp_path: Path) -> Path:
    """An attempt folder with its own ``.venv``."""
    folder = tmp_path / "work" / "1311-attempt"
    (folder / ".venv" / "bin").mkdir(parents=True)
    return folder


def _acp_env(attempt: Path) -> dict[str, str]:
    adapter = AcpAdapter(command="some-engine", acp_args=("acp",))
    return dict(_inner(adapter, "_engine_environment")(str(attempt)))


def _claude_env(attempt: Path) -> dict[str, str]:
    """What the Claude Code engine gets: the SDK lays ``options.env`` over this process's environment."""
    adapter = ClaudeCodeAdapter(client_factory=lambda _options: None)
    adapter.refusals = RefusalCounter(lambda _name, _input: False, attempt_id="a-t-GH-1311-abc")
    options = _inner(adapter, "_delivery_options")(cwd=str(attempt), session_id="s-1")
    return {**os.environ, **options.env}


def _assert_no_operator_python(env: dict[str, str], operator: Path) -> None:
    assert not env.get("VIRTUAL_ENV")
    for entry in env["PATH"].split(os.pathsep):
        assert not entry.startswith(str(operator)), entry


@pytest.mark.parametrize("build", [_acp_env, _claude_env], ids=["acp", "claude-code"])
def test_neither_adapter_hands_the_engine_the_operators_python(
    build: Any, operator: Path, attempt: Path
) -> None:
    """Criterion 1: no ``VIRTUAL_ENV`` and no ``PATH`` entry in the operator's checkout or its ``.venv``."""
    env = build(attempt)
    _assert_no_operator_python(env, operator)
    assert "/usr/bin" in env["PATH"].split(os.pathsep)


@pytest.mark.parametrize("build", [_acp_env, _claude_env], ids=["acp", "claude-code"])
def test_the_engine_path_starts_with_the_attempts_own_venv(build: Any, operator: Path, attempt: Path) -> None:
    """Criterion 2: ``uv run`` and ``python`` in the attempt find the attempt's own ``.venv/bin`` first."""
    env = build(attempt)
    assert env["PATH"].split(os.pathsep)[0] == str(attempt / ".venv" / "bin")
    _assert_no_operator_python(env, operator)


def test_an_attempt_without_a_venv_adds_nothing(tmp_path: Path) -> None:
    """With no ``.venv`` in the attempt, the path is only cleaned, never given a missing folder."""
    assert (
        engine_path("/a/bin:/usr/bin", workspace=str(tmp_path), roots=[tmp_path / "x"]) == "/a/bin:/usr/bin"
    )


def test_a_home_folder_is_never_taken_for_the_operators_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``.venv`` straight under a folder with no project drops only that ``.venv``, never its neighbours."""
    home = tmp_path / "home"
    (home / ".venv" / "bin").mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", str(home / ".venv"))
    monkeypatch.setenv("PATH", os.pathsep.join([str(home / ".venv" / "bin"), str(home / ".local" / "bin")]))
    env = _acp_env(tmp_path / "no-attempt")
    assert env["PATH"].split(os.pathsep) == [str(home / ".local" / "bin")]


def test_the_brief_names_uv_run_in_the_attempt_and_forbids_active() -> None:
    """Criterion 3: the brief every engine gets says how to run Python in the attempt folder."""
    assert "`uv run`" in MECHANICAL_FAULTS_RULE
    assert "attempt folder" in MECHANICAL_FAULTS_RULE
    assert "never `--active`" in MECHANICAL_FAULTS_RULE


# -- The attempt mark survives the scrub, and only a delivery carries it (issue #5460) --

ATTEMPT_ID = "a-t-GH-4310-2"
MARK = "4310.2"


def _marked_acp_env(attempt: Path) -> dict[str, str]:
    adapter = AcpAdapter(command="some-engine", acp_args=("acp",))
    adapter.__dict__["_current_attempt_id"] = ATTEMPT_ID  # start_work sets it before the spawn
    return dict(_inner(adapter, "_engine_environment")(str(attempt)))


def _marked_claude_env(attempt: Path) -> dict[str, str]:
    adapter = ClaudeCodeAdapter()
    adapter.refusals = RefusalCounter(lambda _name, _input: False, attempt_id=ATTEMPT_ID)
    options = _inner(adapter, "_delivery_options")(cwd=str(attempt), session_id="s-1")
    return {**os.environ, **options.env}


@pytest.mark.parametrize("build", [_marked_acp_env, _marked_claude_env], ids=["acp", "claude-code"])
def test_a_delivery_session_keeps_its_attempt_mark_through_the_scrub(
    build: Any, operator: Path, attempt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivery's engine session holds ``DEVORG_ATTEMPT=4310.2`` with the operator's Python removed."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    env = build(attempt)
    assert env[ATTEMPT_ENV] == MARK
    _assert_no_operator_python(env, operator)


def test_the_self_reviews_tests_carry_the_attempts_check_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tests a fix is proved by run with the attempt's mark, as the local checks do."""
    seen: dict[str, str] = {}

    def run(command: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setenv(ATTEMPT_ENV, MARK)  # started from a marked process, the tests still run as checks
    monkeypatch.setattr(self_review_step, "run_check", run)
    assert self_review_step.sandboxed_tests(tmp_path, attempt_id=ATTEMPT_ID)(["tests/test_a.py"])
    assert seen[CHECK_ENV] == MARK
    assert ATTEMPT_ENV not in seen


def test_the_self_review_round_hands_its_tests_the_delivery_s_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round the opening pull request runs passes its attempt id on to the tests it runs."""
    asked: dict[str, object] = {}

    def tests(_folder: Path, *, attempt_id: str = "") -> Any:
        asked["attempt_id"] = attempt_id
        return lambda _tests: True

    monkeypatch.setattr(self_review_step, "sandboxed_tests", tests)
    monkeypatch.setattr(self_review_step, "run_self_review", lambda *_args, **_kwargs: None)
    given = {"diff": "", "issue": "", "branch": "b", "attempt_id": ATTEMPT_ID}
    self_review_step.self_review(object(), lambda *_args: "", tmp_path, lambda _record: None, given)
    assert asked["attempt_id"] == ATTEMPT_ID


def test_a_session_outside_a_delivery_carries_no_mark(
    operator: Path, attempt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Claude Code conversation that is no delivery, and the process that starts it, stay unmarked."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    adapter = ClaudeCodeAdapter()
    options = _inner(adapter, "_options")(session_id="s-1", cwd=str(attempt), resume=False)
    assert ATTEMPT_ENV not in {**os.environ, **options.env}
    assert ATTEMPT_ENV not in _acp_env(attempt)
    _marked_claude_env(attempt)
    assert ATTEMPT_ENV not in os.environ
    _assert_no_operator_python(options.env, operator)
