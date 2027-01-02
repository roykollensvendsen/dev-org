"""A delivery attempt's engine and checks run in a dev-org home of their own (#647).

#642 kept the pytest process itself off the live loop's ``loop-stop`` and
``follow.jsonl``; it could not reach a subprocess. On 11.12 a check's
subprocess still wrote the live marker and stopped the loop. These tests pin
the subprocess guard: the two dev-org overrides move every dev-org folder,
``service.CONFIG_DIR`` included, and a delivery hands its engine and its
checks the attempt's own ``.devorg-sandbox/``, so whatever they run lands in
the attempt and never in the operator's folders. The in-process guard stays
pinned by ``test_suite_leaves_the_live_loop_alone.py``.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

import pytest

from dev_org.adapters.agents.acp import OWNER_ENV, OpenCodeApcAdapter
from dev_org.core.delivery.steps.delivery import run_check
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner
from dev_org.foundation.state import forms
from dev_org.foundation.state.created_things import CREATED_FILENAME


def _git(cwd: pathlib.Path, *args: str) -> str:
    """Run git in ``cwd`` and return its output."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    tree = tmp_path / "project"
    tree.mkdir()
    _git(tree, "init", "-b", "main")
    _git(tree, "config", "user.email", "test@dev-org.local")
    _git(tree, "config", "user.name", "dev-org test")
    (tree / "docs").mkdir()
    (tree / "docs" / "README.md").write_text("Docs root.\n")
    _git(tree, "add", ".")
    _git(tree, "commit", "-m", "init")
    return tree


@pytest.fixture
def operator(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A stand-in operator home: ``HOME`` and the ``XDG_*`` folders point inside it.

    A check that escaped the sandbox would resolve its dev-org folders here,
    exactly as on the rig it resolves them to the operator's real folders.
    """
    home = tmp_path / "operator"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    for name in (forms.STATE_DIR_ENV, forms.CONFIG_DIR_ENV, forms.LOG_DIR_ENV, forms.WORKTREES_ROOT_ENV):
        monkeypatch.delenv(name, raising=False)
    return home


def _files_under(folder: pathlib.Path) -> list[pathlib.Path]:
    """Every file below ``folder``, for a clear failure message."""
    return sorted(path for path in folder.rglob("*") if path.is_file())


def _written_by_checks(operator: pathlib.Path) -> list[pathlib.Path]:
    """Every file in the operator's home that the delivery itself did not keep.

    The delivering process records the working copy and branch it is about to
    make in its own state folder's ``created.jsonl`` (DEL-R36, issue #5813);
    on the rig that is the operator's state folder, which is right. It also
    takes and releases its issue's claim under a lock file beside the claim
    (issue #6837), and the empty lock file stays, as a kernel lock's file must.
    Only what a check wrote must never be here, so those are left out.
    """
    state = operator / ".local" / "state" / "dev-org"
    own_record = state / CREATED_FILENAME
    claims = state / "claims"
    return [
        path
        for path in _files_under(operator)
        if path != own_record and not (path.parent == claims and path.suffix == ".lock")
    ]


def test_only_the_deliverys_own_files_are_left_out_of_the_check_writes(tmp_path: pathlib.Path) -> None:
    """The claim lock and the delivery's record are left out; a check's write is not.

    Issue #6876: the claim lock of issue #6837 turned main red; leaving it out
    must not hide a check that writes a claim, or a lock anywhere else.
    """
    state = tmp_path / ".local" / "state" / "dev-org"
    claims = state / "claims"
    claims.mkdir(parents=True)
    kept = [state / CREATED_FILENAME, claims / "GH-77.lock"]
    written = [claims / "GH-77.json", state / "GH-77.lock", tmp_path / ".config" / "dev-org" / "follow.jsonl"]
    written[-1].parent.mkdir(parents=True)
    for path in kept + written:
        path.write_text("")

    assert _written_by_checks(tmp_path) == sorted(written)


def test_the_dev_org_overrides_win_over_xdg(operator: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``DEVORG_STATE_DIR``/``DEVORG_CONFIG_DIR`` name the folders outright."""
    assert forms.state_dir() == operator / ".local" / "state" / "dev-org"
    assert forms.config_dir() == operator / ".config" / "dev-org"
    monkeypatch.setenv(forms.STATE_DIR_ENV, "/attempt/state")
    monkeypatch.setenv(forms.CONFIG_DIR_ENV, "/attempt/config")
    assert forms.state_dir() == pathlib.Path("/attempt/state")
    assert forms.config_dir() == pathlib.Path("/attempt/config")
    assert forms.loop_stop_path() == pathlib.Path("/attempt/state/loop-stop")


def test_a_subprocess_resolves_config_dir_like_every_other_folder(operator: pathlib.Path) -> None:
    """``service.CONFIG_DIR`` is ``forms.config_dir()``: XDG and the override move it.

    Before #647 it was ``Path.home()``-based in every process, so a check's
    subprocess wrote the operator's ``follow.jsonl`` whatever it was told.
    """
    probe = (
        "from dev_org.service.loop import loop_control, service; "
        "print(service.CONFIG_DIR); print(loop_control.STOP_MARKER)"
    )
    env = dict(os.environ)
    done = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, check=True)
    assert done.stdout.split() == [
        str(operator / ".config" / "dev-org"),
        str(operator / ".local" / "state" / "dev-org" / "loop-stop"),
    ]
    env.update({forms.CONFIG_DIR_ENV: "/attempt/config", forms.STATE_DIR_ENV: "/attempt/state"})
    done = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["/attempt/config", "/attempt/state/loop-stop"]


def test_the_attempt_sandbox_is_inside_the_attempt_and_invisible_to_git(workspace: pathlib.Path) -> None:
    """The sandbox lies in ``<attempt>/.devorg-sandbox/`` and is never committed."""
    env = forms.attempt_sandbox(workspace)
    sandbox = workspace / forms.SANDBOX_DIRNAME
    assert env[forms.STATE_DIR_ENV] == str(sandbox / "state")
    assert env[forms.CONFIG_DIR_ENV] == str(sandbox / "config")
    assert env[forms.LOG_DIR_ENV] == str(sandbox / "state" / "log")
    assert all(pathlib.Path(value).is_relative_to(sandbox) for value in env.values())
    (sandbox / "state" / "loop-stop").write_text("stop\n")
    assert _git(workspace, "status", "--porcelain") == ""
    assert forms.attempt_sandbox(workspace) == env  # a second call reuses it


def test_a_delivery_attempts_checks_write_only_inside_its_sandbox(
    workspace: pathlib.Path, operator: pathlib.Path
) -> None:
    """#647 AC: a check that runs ``dev-org stop`` and writes the trace stays in the attempt.

    The check is what a suite run on the rig does (11.12 09:37Z): a
    subprocess asks the loop to stop and appends to ``follow.jsonl``. With
    the operator's folders one ``HOME`` away, both files must appear in the
    attempt's sandbox and nowhere in the operator's home.
    """
    stop = f"{sys.executable} -c 'from dev_org import cli; cli.main([\"stop\"])'"
    trace = (
        f"{sys.executable} -c 'from dev_org.service.loop import service; "
        '(service.CONFIG_DIR / "follow.jsonl").write_text("{}\\n")\''
    )
    runner, git = _make_runner(workspace, verify_commands=(stop, trace))

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert "FAILED" not in body, body
    assert _written_by_checks(operator) == []
    sandboxes = [path for path in workspace.parent.rglob(forms.SANDBOX_DIRNAME) if path.is_dir()]
    assert len(sandboxes) == 1
    sandbox = sandboxes[0]
    assert (sandbox / "state" / "loop-stop").is_file()
    assert (sandbox / "config" / "follow.jsonl").is_file()


def test_the_engine_process_gets_the_attempts_dev_org_home(tmp_path: pathlib.Path) -> None:
    """#647 AC: the engine's environment carries the sandbox, not the engine's XDG folders.

    The engine keeps its own login under ``XDG_*``; only dev-org's folders
    move, and the settings' key and the owner mark are still there.
    """
    adapter = OpenCodeApcAdapter(
        model="engy/deepseek-v4-flash-0731",
        engine_env={"ENGY_API_KEY": "sk-engy-x"},
    )
    attempt = tmp_path / "attempt"
    attempt.mkdir()

    env = adapter._engine_environment(str(attempt))  # noqa: SLF001 - direct contract test

    sandbox = attempt / forms.SANDBOX_DIRNAME
    assert env[forms.STATE_DIR_ENV] == str(sandbox / "state")
    assert env[forms.CONFIG_DIR_ENV] == str(sandbox / "config")
    assert env["ENGY_API_KEY"] == "sk-engy-x"
    assert OWNER_ENV in env
    assert not any(name.startswith("XDG_") for name in env)


def test_a_steering_prompt_reuses_the_attempts_sandbox(tmp_path: pathlib.Path) -> None:
    """An engine process spawned later for the same attempt keeps its sandbox."""
    adapter = OpenCodeApcAdapter(model="engy/deepseek-v4-flash-0731")
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    adapter._workspace = str(attempt)  # noqa: SLF001 - what start_work/deliver_issue record

    env = adapter._engine_environment()  # noqa: SLF001 - direct contract test

    assert env[forms.STATE_DIR_ENV] == str(attempt / forms.SANDBOX_DIRNAME / "state")


def _gone(pid: int, *, within_s: float = 5.0) -> bool:
    """Whether ``pid`` stopped running (or is only a zombie) within ``within_s``."""
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        try:
            state = pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError, ProcessLookupError:
            return True
        if state in {"Z", "X"}:
            return True
        time.sleep(0.05)
    return False


def test_a_check_runs_in_a_session_of_its_own(tmp_path: pathlib.Path) -> None:
    """#647 AC: verification starts a new session, so its children share one group."""
    ids = "json.dumps([os.getsid(0), os.getpgid(0), os.getpid()])"
    probe = f"{sys.executable} -c 'import os, json; print({ids})'"
    done = run_check(probe, cwd=tmp_path, env=os.environ, timeout=30)
    sid, pgid, _pid = json.loads(done.stdout)
    assert sid != os.getsid(0)
    assert pgid == sid  # the shell leads its own group; the probe is in it


def test_a_timed_out_check_takes_its_whole_process_group_down(tmp_path: pathlib.Path) -> None:
    """#647 AC: on timeout the group dies, not only the shell.

    ``subprocess.run`` killed only the shell, so a test server or a ``uv``
    child the check started kept running after the delivery moved on.
    """
    pidfile = tmp_path / "child.pid"
    command = f"sleep 60 & echo $! > {pidfile}; wait"

    with pytest.raises(subprocess.TimeoutExpired):
        run_check(command, cwd=tmp_path, env=os.environ, timeout=1)

    assert _gone(int(pidfile.read_text()))


def test_a_check_leaves_nothing_running_when_it_ends(tmp_path: pathlib.Path) -> None:
    """A check that ends in time still takes what it left in its group with it."""
    pidfile = tmp_path / "child.pid"
    command = f"sleep 60 >/dev/null 2>&1 & echo $! > {pidfile}"

    done = run_check(command, cwd=tmp_path, env=os.environ, timeout=30)

    assert done.returncode == 0
    assert _gone(int(pidfile.read_text()))


#: What a branch from before #647 runs: its dev-org knows only the XDG folders
#: and ``HOME``, not the dev-org overrides (``forms.config_dir`` at 10.12).
OLD_CODE = (
    "import os, pathlib; "
    "c = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.environ['HOME'], '.config'); "
    "s = os.environ.get('XDG_STATE_HOME') or os.path.join(os.environ['HOME'], '.local', 'state'); "
    "pathlib.Path(c, 'dev-org').mkdir(parents=True, exist_ok=True); "
    "pathlib.Path(s, 'dev-org').mkdir(parents=True, exist_ok=True); "
    "pathlib.Path(c, 'dev-org', 'follow.jsonl').write_text('{}\\n'); "
    "pathlib.Path(s, 'dev-org', 'loop-stop').write_text('')"
)


def test_the_checks_of_an_old_branch_stay_in_the_sandbox_too(
    workspace: pathlib.Path, operator: pathlib.Path
) -> None:
    """Code that knows no dev-org override still writes only inside the attempt.

    On 11.12 the attempts of #418 ran on a branch from the day before, and its
    tests wrote ``issue 1`` and ``issue 2`` rows into the operator's
    ``follow.jsonl`` and touched the live ``loop-stop``.
    """
    old = f'{sys.executable} -c "{OLD_CODE}"'
    runner, git = _make_runner(workspace, verify_commands=(old,))

    runner.deliver(external_id="GH-78")

    body = git.bodies[next(iter(git.bodies))]
    assert "FAILED" not in body, body
    assert _written_by_checks(operator) == []
    sandbox = next(path for path in workspace.parent.rglob(forms.SANDBOX_DIRNAME) if path.is_dir())
    assert (sandbox / "xdg" / "config" / "dev-org" / "follow.jsonl").is_file()
    assert (sandbox / "xdg" / "state" / "dev-org" / "loop-stop").is_file()


def test_an_old_delivery_branch_catches_up_with_main_before_the_engine(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A branch left by an earlier attempt is rebased onto main before the engine runs.

    Otherwise the engine and its tests run the old code, safety fixes missing.
    """
    origin = tmp_path / "origin-old.git"
    _git(workspace, "clone", "--bare", str(workspace), str(origin))
    _git(workspace, "remote", "add", "origin", str(origin))
    _git(workspace, "checkout", "-b", "devorg-t-GH-418-fix")
    (workspace / "docs" / "work.md").write_text("Earlier attempt.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "docs: Keep the earlier attempt's work")
    _git(workspace, "checkout", "main")
    (workspace / "fix.txt").write_text("A later safety fix on main.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "fix: A later safety fix")
    _git(workspace, "push", "origin", "main")

    runner, _ = _make_runner(workspace)
    runner._ensure_clean_workspace("devorg-t-GH-418-fix")  # noqa: SLF001 - the prep step the engine runs after

    assert (workspace / "fix.txt").is_file()
    assert (workspace / "docs" / "work.md").is_file()
    assert _git(workspace, "merge-base", "--is-ancestor", "origin/main", "HEAD") == ""
