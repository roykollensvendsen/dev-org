"""dev-org check isolates the live progress trace and gates the project model.

A running delivery writes the follow trace, and the documented-commands
tests read it — so a live delivery's own trace could turn a sound
`dev-org check` red. The check moves the trace aside for its run and
restores it afterwards, so the result is the same whether or not a
delivery is in flight. This proves that isolation.

The check is also the loud gate for the mandatory project model (issue
#484): a rig update that drops config.toml must fail the check here,
where the operator looks, so the refusal is caught before any delivery
ever dies with "no model is named". A config without the model fails the
gate; with it, the check proceeds to the code gates.
"""

from __future__ import annotations

import subprocess

import pytest

from dev_org import cli
from dev_org.cli_shell import CliError
from dev_org.commands.check import _JUNIT_XML


def _ran(args: object) -> int:
    """The check's exit code, whether it returned one or raised the shell's error."""
    try:
        return cli.check(args)
    except CliError as error:
        code = int(error.exit)
    assert code in (0, 1)
    return code


def test_check_isolates_and_restores_the_trace(tmp_path, monkeypatch) -> None:
    """A trace present during check is moved aside and restored unchanged."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"event_type": "session.started"}\n')
    original = trace.read_text(encoding="utf-8")

    args = type("Args", (), {"command": "check"})()
    assert _ran(args) in (0, 1)  # the check ran without a trace-induced crash
    assert trace.exists()  # restored
    assert trace.read_text(encoding="utf-8") == original  # unchanged
    assert not (tmp_path / "follow.jsonl.check-bak").exists()  # no leftover


def test_check_with_no_trace_leaves_nothing_behind(tmp_path, monkeypatch) -> None:
    """No trace in flight: the check runs and creates no backup file."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)

    args = type("Args", (), {"command": "check"})()
    assert _ran(args) in (0, 1)
    assert not (tmp_path / "follow.jsonl.check-bak").exists()


def test_check_never_passes_the_real_engine_optin_to_a_gate(tmp_path, monkeypatch) -> None:
    """A check strips DEVORG_REAL_ENGINES, so no gate can start a real engine (t-GH-384).

    The opt-in exists for a manual run of one live adapter test; a check is
    never that run, even in a shell where the operator exported the flag.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cli, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    (tmp_path / "config.toml").write_text('[project]\nmodel = "a-model"\n', encoding="utf-8")
    monkeypatch.setenv("DEVORG_REAL_ENGINES", "1")
    seen: list[dict[str, str] | None] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if kwargs.get("shell"):  # a gate; the hook install below is not one
            env = kwargs.get("env")
            seen.append(env if isinstance(env, dict) else None)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("dev_org.commands.check.subprocess.run", fake_run)

    args = type("Args", (), {"command": "check"})()
    result = cli.check(args)

    assert result == 0
    assert seen  # every gate ran through the fake
    for env in seen:
        assert env is not None
        assert "DEVORG_REAL_ENGINES" not in env


def test_check_points_the_checkout_at_the_repository_hooks(tmp_path, monkeypatch) -> None:
    """Install is how `dev-org check` arms the pre-commit hook, so it must work.

    A value a user already chose must be respected (never clobbered), which
    is why the helper checks the current setting before writing. A fresh
    checkout has none, so this proves both the write and that it is a no-op
    once set.
    """
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)

    cli._install_hooks()  # noqa: SLF001 - the test targets the exact install step

    got = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    assert got.stdout.strip() == ".githooks"

    # Installing again is a no-op: the configured value is unchanged.
    cli._install_hooks()  # noqa: SLF001
    again = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    assert again.stdout.strip() == ".githooks"


def test_check_writes_the_local_check_results_as_junit(tmp_path, monkeypatch) -> None:
    """The check's pytest gate writes each test's result under .devorg/junit.xml (GIT-R27).

    The delivery's evidence lines are matched to the test that proves each
    criterion, read from `.devorg/junit.xml` (GIT-R27). So `dev-org check`,
    the host project's local checks, must hand that file to the delivery.
    The pytest gate carries the junit output path and creates its directory
    first, because a missing directory would make pytest refuse the path.
    """
    monkeypatch.chdir(tmp_path)
    gates_run: list[str] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[object]:
        if kwargs.get("shell") and args:
            gates_run.append(str(args[0]))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("dev_org.commands.check.subprocess.run", fake_run)
    monkeypatch.setattr("dev_org.commands.check.os.environ", {})  # the run is never "inside pytest"

    args = type("Args", (), {"command": "check"})()
    assert cli.check(args) == 0

    assert _JUNIT_XML == ".devorg/junit.xml"
    pytest_gate = next(g for g in gates_run if "pytest" in g)
    assert f"--junitxml={_JUNIT_XML}" in pytest_gate
    assert "mkdir -p .devorg" in pytest_gate


def test_check_never_clobbers_a_chosen_hooks_path(tmp_path, monkeypatch) -> None:
    """A user's own hooks path is respected, not overwritten."""
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "core.hooksPath", "custom-hooks"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    monkeypatch.chdir(tmp_path)

    cli._install_hooks()  # noqa: SLF001

    got = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    assert got.stdout.strip() == "custom-hooks"


def test_check_fails_loudly_when_the_project_model_is_missing(tmp_path, monkeypatch) -> None:
    """Without ``[project] model`` the check refuses before any gate.

    This is the loud gate (issue #484): a rig update that drops config.toml
    leaves ``[project] model`` absent, and the refusal here, where the
    operator runs the check, must name the missing setting and the fix — the
    same words every subsequent delivery would otherwise die on with "no
    model is named".
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cli, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    config = tmp_path / "config.toml"
    config.write_text('[project]\nengine = "opencode"\n', encoding="utf-8")

    args = type("Args", (), {"command": "check"})()
    with pytest.raises(CliError) as raised:
        cli.check(args)

    error = raised.value
    assert int(error.exit) == 1
    assert "model is missing" in str(error)
    # The refusal names the missing setting and the fix (the message's why and
    # next lines both point at the exact config.toml path).
    named = "\n".join(str(part) for part in (error.message, error.why, error.next))
    assert "config.toml" in named


def test_check_fails_when_config_is_absent(tmp_path, monkeypatch) -> None:
    """No config.toml at all is the same refusal as one without the model.

    A dropped config file is exactly the symptom this gate exists to catch:
    the file is gone, so ``[project] model`` is absent, and the check must
    refuse rather than let every delivery die later.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cli, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    args = type("Args", (), {"command": "check"})()
    with pytest.raises(CliError) as raised:
        cli.check(args)
    assert int(raised.value.exit) == 1


def test_check_proceeds_when_the_project_model_is_set(tmp_path, monkeypatch) -> None:
    """With ``[project] model`` set, the check runs its normal gates (BL1)."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cli, "PROJECT_SETTINGS_FILE", tmp_path / "config.toml")
    config = tmp_path / "config.toml"
    config.write_text(
        '[project]\nengine = "opencode"\nmodel = "some-model"\n',
        encoding="utf-8",
    )
    seen: list[dict[str, str] | None] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if kwargs.get("shell"):  # a gate; the hook install below is not one
            seen.append(kwargs.get("env") if isinstance(kwargs.get("env"), dict) else None)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("dev_org.commands.check.subprocess.run", fake_run)

    result = cli.check(type("Args", (), {"command": "check"})())

    assert result == 0
    assert seen  # the model gate passed, so the code gates ran
