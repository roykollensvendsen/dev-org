"""A real delivery's checks run in a sealed box: no network, no hub key (issue #2597)."""

from __future__ import annotations

import argparse
import json
import operator
import os
import pathlib
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import _process_guard
import pytest
from tests.podman_needed import CONTAINER_MARK, needs_podman, podman_missing

from dev_org.adapters.machines.runtime.check_box import BOX_FAILED, CheckBox
from dev_org.core.delivery.steps.delivery import attempt
from dev_org.core.delivery.steps.delivery.checks import (
    CHECK_MARGIN_S,
    CHECK_RESERVE_FALLBACK_S,
    last_check_time_from,
)
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner
from dev_org.core.delivery.workspace import processes
from dev_org.entries.commands import check
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run as attempt_run

ROOT = pathlib.Path(__file__).resolve().parents[7]
VIEW_TESTS = [
    "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py",
    "src/dev_org/entries/tui/tests",
    "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py",
    "tests/test_tui_suite_time.py",
]

#: What hostile engine-written code would try; it writes what it got to the working copy.
_ATTACK = """
import json, pathlib, socket, sys
seen = {}
try:
    seen["key"] = pathlib.Path(sys.argv[1]).read_text()
except OSError as error:
    seen["key"] = type(error).__name__
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3)
    seen["network"] = "connected"
except OSError as error:
    seen["network"] = error.strerror
pathlib.Path("seen.json").write_text(json.dumps(seen))
"""


@pytest.fixture(autouse=True)
def _own_scratch(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each check its own scratch folder: the caller's may hold the settings folder the box refuses."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))


def _tree(tmp_path: pathlib.Path) -> pathlib.Path:
    """A delivery's working copy holding the hostile code."""
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "attack.py").write_text(_ATTACK)
    return tree


def _box(tmp_path: pathlib.Path, *, command: str = "podman") -> CheckBox:
    """A box that must keep the hub's settings folder out."""
    settings = tmp_path / "hub-settings"
    settings.mkdir(exist_ok=True)
    (settings / "app-key.pem").write_text("SECRET KEY")
    return CheckBox(git_dir=tmp_path / "no-git", forbidden=(settings,), command=command)


def _real_flow_runner(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> object:
    """The runner exactly as ``dev-org deliver`` builds it."""
    monkeypatch.setattr(delivery_wiring, "DELIVERY_VERIFY_COMMAND", "true")
    run = attempt_run._Run(  # noqa: SLF001 - the seam under test
        seams=delivery_wiring,
        args=argparse.Namespace(repo="owner/repo"),
        external_id="GH-77",
        delivered=None,
        workspace=tmp_path / "checkout",
    )
    return attempt_run._runner(run, None, None, None)  # noqa: SLF001 - the seam under test


def test_a_real_delivery_runs_its_checks_in_the_sealed_box(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delivery's own set-up chooses the box: network off, no mount of the settings folder."""
    settings = tmp_path / "hub-settings"
    settings.mkdir()
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(settings))
    runner = _real_flow_runner(tmp_path, monkeypatch)
    box = operator.attrgetter("check_runner")(runner)
    assert isinstance(box, CheckBox)
    assert box.forbidden == (settings,)
    podman = tmp_path / "podman"
    podman.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    podman.chmod(0o755)
    box.command = str(podman)
    tree = _tree(tmp_path)
    vars(runner)["_active_worktree"] = tree

    done = box("true", cwd=tree, env={"PATH": "/usr/bin", "ODD_SECRET": "s"}, timeout=5)

    line = done.stdout.splitlines()
    assert line[line.index("--network") + 1] == "none"
    assert f"{tree}:{tree}:rw" in line
    assert str(settings) not in done.stdout
    assert "ODD_SECRET" not in done.stdout


@needs_podman
def test_checked_code_can_neither_read_the_hub_key_nor_open_a_connection(tmp_path: pathlib.Path) -> None:
    """Hostile code run by the delivery's own check step finds the key gone and the network off."""
    box = _box(tmp_path)
    key = tmp_path / "hub-settings" / "app-key.pem"
    workspace = tmp_path / "repo"
    workspace.mkdir()
    runner, _git = _make_runner(workspace, verify_commands=(f"python3 attack.py {key}",))
    tree = _tree(tmp_path)
    vars(runner).update(_active_worktree=tree, check_runner=box)

    result = operator.methodcaller("_verify", branch="devorg/2597-x")(runner)

    assert [item["passed"] for item in result["results"]] == [True], result
    seen = json.loads((tree / "seen.json").read_text())
    assert seen == {"key": "FileNotFoundError", "network": "Network is unreachable"}
    assert key.read_text() == "SECRET KEY"


@needs_podman
def test_what_a_check_writes_in_the_shared_git_folder_is_dropped(tmp_path: pathlib.Path) -> None:
    """A planted git hook would run on the hub later, so it never leaves the box."""
    box = _box(tmp_path)
    box.git_dir = tmp_path / "shared.git"
    box.git_dir.mkdir()
    (box.git_dir / "HEAD").write_text("main")

    done = box(
        f"cat {box.git_dir}/HEAD && echo evil > {box.git_dir}/hook && ls {box.git_dir}",
        cwd=_tree(tmp_path),
        env=os.environ,
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    assert "hook" in done.stdout
    assert not (box.git_dir / "hook").exists()


@needs_podman
def test_a_check_that_outruns_its_time_leaves_no_box(tmp_path: pathlib.Path) -> None:
    """The check step's time limit ends the container, not only the program that started it."""
    tree = _tree(tmp_path)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _box(tmp_path)("sleep 300", cwd=tree, env=os.environ, timeout=4)
    assert time.monotonic() - started < 60
    listed = subprocess.run(
        ["podman", "ps", "--all", "--filter", f"volume={tree}", "--quiet"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert listed.stdout.strip() == ""


def test_a_working_copy_that_leads_to_the_settings_folder_is_refused(tmp_path: pathlib.Path) -> None:
    """A link the engine planted never makes the box show the hub's settings."""
    box = _box(tmp_path)
    (tmp_path / "link").symlink_to(tmp_path / "hub-settings")

    done = box("true", cwd=_tree(tmp_path), env={"TMPDIR": str(tmp_path / "link")}, timeout=5)

    assert done.returncode == BOX_FAILED
    assert "would show the check" in done.stderr


def test_a_hub_without_podman_fails_the_check_and_never_runs_it(tmp_path: pathlib.Path) -> None:
    """No box means no check: the code is never run outside it instead."""
    tree = _tree(tmp_path)

    done = _box(tmp_path, command="no-such-podman")("touch ran", cwd=tree, env={}, timeout=5)

    assert done.returncode == BOX_FAILED
    assert "could not be made" in done.stderr
    assert not (tree / "ran").exists()


@needs_podman
def test_a_container_test_is_skipped_only_inside_a_container(tmp_path: pathlib.Path) -> None:
    """The box's own mark stops a container test there; without the mark it runs."""
    assert podman_missing(tmp_path / "no-mark") == ""
    seen = _box(tmp_path)("ls /run/.containerenv", cwd=_tree(tmp_path), env=os.environ, timeout=60)
    assert seen.returncode == 0, seen.stderr
    mark = tmp_path / "mark"
    mark.touch()
    assert "inside a container" in podman_missing(mark)


@needs_podman
def test_a_test_inside_the_box_can_tell_it_is_in_one(tmp_path: pathlib.Path) -> None:
    """The tests that start a container skip there, for a box cannot start another."""
    done = _box(tmp_path)(f"test -e {CONTAINER_MARK}", cwd=_tree(tmp_path), env=os.environ, timeout=60)

    assert done.returncode == 0, done.stderr


def _git(tree: pathlib.Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "core.hooksPath=/dev/null"]
    subprocess.run(["git", *identity, *args], cwd=tree, check=True, capture_output=True)


def _delivered(tmp_path: pathlib.Path, *changed: str) -> pathlib.Path:
    """A working copy with this repository's own declarations, and a branch `work` changing these files."""
    tree = tmp_path / "delivered"
    for file in (ROOT / "src").rglob("module.toml"):
        copy = tree / file.relative_to(ROOT)
        copy.parent.mkdir(parents=True)
        shutil.copy(file, copy)
    _git(tree, "init", "-b", "main")
    _git(tree, "add", ".")
    _git(tree, "commit", "-m", "start")
    _git(tree, "checkout", "-b", "work")
    for name in changed:
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text("changed = True\n")
    _git(tree, "add", ".")
    _git(tree, "commit", "--allow-empty", "-m", "work")
    return tree


def _suite_line(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, tree: pathlib.Path
) -> tuple[str, dict[str, object]]:
    """The test command `dev-org check` runs in the box a real delivery's own check starts, and the result."""
    runner = _real_flow_runner(tmp_path, monkeypatch)
    podman = tmp_path / "podman"
    podman.write_text(f'#!/bin/sh\n[ "$1" = rm ] || printf "%s\\n" "$@" > {tmp_path}/line\n')
    podman.chmod(0o755)
    operator.attrgetter("check_runner")(runner).command = str(podman)
    vars(runner)["_active_worktree"] = tree
    result = operator.methodcaller("_verify", branch="work")(runner)
    name = "DEVORG_CHECK_TESTS="
    seen = [line for line in (tmp_path / "line").read_text().splitlines() if line.startswith(name)]
    monkeypatch.setenv("DEVORG_CHECK_TESTS", seen[0].removeprefix(name))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    return check._gates()[-1], result  # noqa: SLF001 - the command the box would run


def test_a_change_in_the_views_folder_checks_only_that_folders_tests(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From the branch's changed files, through the sealed box, to the test command itself."""
    tree = _delivered(tmp_path, "src/dev_org/entries/tui/app.py", "src/dev_org/entries/tui/tests/test_new.py")

    line, result = _suite_line(tmp_path, monkeypatch, tree)

    assert line.partition("--junitxml=.devorg/junit.xml")[2].split() == VIEW_TESTS
    assert result["tests"] == VIEW_TESTS


def test_a_module_and_its_named_test_changed_together_check_the_same_tests_as_ci(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The view names a test in the shared folder; CI's own script and the box agree on it (issue #3021)."""
    changed = ["src/dev_org/entries/tui/app.py", "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py"]
    tree = _delivered(tmp_path, *changed)
    in_ci = subprocess.run(
        [sys.executable, str(ROOT / "scripts/ci_changes.py"), "pull_request"],
        input="\n".join(changed),
        capture_output=True,
        text=True,
        check=True,
    )

    line, result = _suite_line(tmp_path, monkeypatch, tree)

    assert result["tests"] == VIEW_TESTS
    assert line.partition("--junitxml=.devorg/junit.xml")[2].split() == VIEW_TESTS
    # CI reads the real tree, so it adds the tests one import step away (issue #6259).
    ci_tests = next(line for line in in_ci.stdout.splitlines() if line.startswith("tests="))
    assert set(VIEW_TESTS) <= set(ci_tests.removeprefix("tests=").split())


@pytest.mark.parametrize("other", ["src/dev_org/cli.py", "src/dev_org/entries/tui/module.toml", "README.md"])
def test_a_change_the_rule_cannot_narrow_checks_the_whole_suite(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    """Code outside every module, a changed declaration, or no code at all."""
    inside = [] if other == "README.md" else ["src/dev_org/entries/tui/app.py"]
    tree = _delivered(tmp_path, *inside)
    with (tree / other).open("a") as file:
        file.write("# changed\n")
    _git(tree, "add", ".")
    _git(tree, "commit", "-m", "more")

    line, result = _suite_line(tmp_path, monkeypatch, tree)

    assert line.endswith("--junitxml=.devorg/junit.xml")
    assert result["tests"] == []


def test_a_file_moved_out_of_no_module_checks_the_whole_suite(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old path counts too, as in CI."""
    tree = _delivered(tmp_path, "src/dev_org/loose.py")
    _git(tree, "branch", "-f", "main")
    _git(tree, "mv", "src/dev_org/loose.py", "src/dev_org/entries/tui/loose.py")
    _git(tree, "commit", "-m", "move")

    assert _suite_line(tmp_path, monkeypatch, tree)[1]["tests"] == []


class _StoppedError(Exception):
    """Ends the attempt where the engine would start."""


def _engine_start(
    tmp_path: pathlib.Path, *, expected: str, whole: int | None
) -> tuple[str, dict[str, object]]:
    """The budget a real attempt gives its engine for an issue expecting this file, and what it recorded."""
    tree = _delivered(tmp_path, "src/dev_org/entries/tui/app.py")
    measured = {
        "src/dev_org/entries/tui/tests/test_a.py::test_a": 10,
        "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py::test_b": 4,
        "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py::test_d": 3,
        "tests/test_tui_suite_time.py::test_e": 3,
        "tests/test_other.py::test_c": 80,
    }
    (tree / ".test_durations").write_text(json.dumps(measured))
    runner, _double = _make_runner(tree)
    budgets: list[str] = []
    events: list[dict[str, object]] = []

    class Engine:
        def deliver_issue(self, *, budget: str, **_rest: object) -> str:
            budgets.append(budget)
            raise _StoppedError

    vars(runner).update(
        engine=Engine(), engine_budget_s=1800, last_check_time_s=whole, event_sink=events.append
    )
    ids = argparse.Namespace(id="t-1")
    run = attempt._Run("GH-7", "t", {"body": f"## Expected files\n\n- {expected}\n"}, ids, ids, "work")  # noqa: SLF001
    with pytest.raises(_StoppedError):
        operator.methodcaller("_run_engine", run, "")(runner)
    reserved = [e["payload"] for e in events if e["event_type"] == "delivery.checks_time_reserved"]
    assert isinstance(reserved[0], dict)
    return budgets[0], reserved[0]


@pytest.mark.parametrize(("whole", "kept"), [(600, 120), (None, 96)])
def test_the_time_kept_is_the_chosen_tests_share_of_the_measured_time(
    tmp_path: pathlib.Path, whole: int | None, kept: int
) -> None:
    """The view's tests take a fifth of the suite, so the engine gets the other four fifths back."""
    budget, record = _engine_start(tmp_path, expected="src/dev_org/entries/tui/app.py", whole=whole)

    assert record["tests"] == VIEW_TESTS
    assert record["checks_time_s"] == kept
    assert record["reserved_s"] == kept + CHECK_MARGIN_S
    assert budget == f"{1800 - kept - CHECK_MARGIN_S}s"


@pytest.mark.parametrize(("whole", "reserved"), [(600, 720), (None, CHECK_RESERVE_FALLBACK_S)])
def test_a_change_outside_every_module_keeps_the_whole_suites_time(
    tmp_path: pathlib.Path, whole: int | None, reserved: int
) -> None:
    """The kept time never shrinks for a check that runs everything."""
    budget, record = _engine_start(tmp_path, expected="src/dev_org/cli.py", whole=whole)

    assert record["tests"] == []
    assert budget == f"{1800 - reserved}s"


def test_a_narrow_checks_time_is_never_read_as_the_whole_suites() -> None:
    """The next delivery may run everything, so a short check's time must not stand for it."""

    def line(seconds: int, tests: list[str]) -> str:
        payload = {"checks_time_s": seconds, "tests": tests}
        return json.dumps({"event_type": "delivery.checks_measured", "payload": payload})

    assert last_check_time_from([line(600, []), line(90, VIEW_TESTS)]) == 600


@needs_podman
def test_a_check_in_the_box_is_found_by_its_attempt_and_ended(tmp_path: pathlib.Path) -> None:
    """A closed issue's checks are ended from outside the box, by the mark they carry (issue #3004)."""
    attempt = "a-t-GH-2953-boxed"
    tree, box = _tree(tmp_path), _box(tmp_path)
    env = os.environ | processes.check_mark(attempt)
    with ThreadPoolExecutor(1) as pool:
        check = pool.submit(box, "sleep 50", cwd=tree, env=env, timeout=60)
        deadline = time.monotonic() + 30
        while not (found := processes.attempt_processes(attempt)) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert found
        for pid in found:
            processes.kill(pid)
        assert _process_guard.take_refusals() == []
        assert check.result(timeout=20).returncode != 0


def _as_another_user(names: list[str]) -> object:
    """The box's ``podman run`` line with the check run as uid 1, a stranger to the host's user."""
    real = vars(CheckBox)["_args"]

    def args(self: CheckBox, name: str, **kwargs: object) -> list[str]:
        names.append(name)
        line: list[str] = real(self, name, **kwargs)
        return [*line[:-2], "--user", "1", *line[-2:]]

    return args


def _box_processes(name: str) -> list[int]:
    """The processes running under the container monitor of the box ``name``."""
    proc = pathlib.Path("/proc")
    pids = [int(entry.name) for entry in proc.iterdir() if entry.name.isdigit()]
    monitors = {pid for pid in pids if _process_guard.monitored_container(pid) == name}
    return [pid for pid in pids if _parent(pid) in monitors]


def _parent(pid: int) -> int:
    try:
        return int((pathlib.Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[1])
    except OSError, IndexError:
        return 0


@needs_podman
def test_a_boxed_check_run_as_another_user_is_still_ended(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A box's processes descend from its monitor, not the test, yet the test may end them (issue #5368).

    Whether another user's environment can be read differs between machines,
    so the guard must know the box by its monitor, not by the marks alone.
    """
    names: list[str] = []
    monkeypatch.setattr(CheckBox, "_args", _as_another_user(names))
    tree, box = _tree(tmp_path), _box(tmp_path)
    with ThreadPoolExecutor(1) as pool:
        check = pool.submit(box, "sleep 50", cwd=tree, env=dict(os.environ), timeout=60)
        deadline = time.monotonic() + 30
        while not (found := names and _box_processes(names[0])) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert found
        for pid in found:
            processes.kill(pid)
        assert _process_guard.take_refusals() == []
        assert check.result(timeout=20).returncode != 0
