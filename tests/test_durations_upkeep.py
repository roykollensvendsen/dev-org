"""Main's upkeep commits fresh test times before the 25% limit (issue #4425).

CI's own refresh could never open its pull request, as the app's key was not
set there, so main turned red on 25.12. These tests run the upkeep against a
real git remote with a stand-in for GitHub, and the night watch's step that
calls it.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import ci_durations
import durations_upkeep

if TYPE_CHECKING:
    from collections.abc import Sequence

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = 100
RUN = "4242"


def _git(root: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)
    return done.stdout


def _loop_checkout(tmp_path: pathlib.Path, untimed: int) -> pathlib.Path:
    """A clone of a remote whose main has 100 test files, ``untimed`` of them without a time."""
    seed = tmp_path / "seed"
    (seed / "tests").mkdir(parents=True)
    (seed / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    for n in range(FILES):
        (seed / "tests" / f"test_m{n}.py").write_text("def test_a():\n    pass\n")
    times = {f"tests/test_m{n}.py::test_a": 0.1 for n in range(untimed, FILES)}
    (seed / ".test_durations").write_text(json.dumps(times))
    _git(seed, "init", "-qb", "main")
    who = ("-c", "user.email=t@example.invalid", "-c", "user.name=t")
    _git(seed, "add", ".")
    _git(seed, *who, "commit", "-qm", "seed")
    loop = tmp_path / "loop"
    _git(tmp_path, "clone", "-q", "--bare", str(seed), str(tmp_path / "origin"))
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin"), str(loop))
    _git(loop, "config", "user.email", "t@example.invalid")
    _git(loop, "config", "user.name", "t")
    return loop


class _GitHub:
    """GitHub with one green main run that timed every test, and the pull requests asked for."""

    def __init__(self, *, green: bool = True) -> None:
        self.green = green
        self.pull_request_open = False
        self.asked: list[tuple[str, ...]] = []

    def __call__(self, args: Sequence[str]) -> tuple[int, str]:
        verb = tuple(args[:2])
        self.asked.append(verb)
        if verb == ("run", "list"):
            return 0, json.dumps([{"databaseId": int(RUN)}] if self.green else [])
        if verb == ("run", "download"):
            self._download(pathlib.Path(args[args.index("--dir") + 1]))
        if verb == ("pr", "list"):
            return 0, '[{"number": 7}]' if self.pull_request_open else "[]"
        if verb == ("pr", "create"):
            self.pull_request_open = True
        return 0, ""

    @staticmethod
    def _download(folder: pathlib.Path) -> None:
        for group in range(4):
            cases = "".join(
                f'<testcase classname="tests.test_m{n}" name="test_a" time="2.5"/>'
                for n in range(group, FILES, 4)
            )
            (folder / f"junit-{group}").mkdir(parents=True)
            (folder / f"junit-{group}" / "junit.xml").write_text(f"<testsuites>{cases}</testsuites>")


def test_a_share_of_20_percent_starts_the_measuring_and_19_does_not(tmp_path: pathlib.Path) -> None:
    """At 19% nothing is asked of GitHub; at 20% the new times are committed and proposed."""
    for folder in ("below", "reached"):
        (tmp_path / folder).mkdir()
    below, reached = _GitHub(), _GitHub()
    assert durations_upkeep.refresh_main(_loop_checkout(tmp_path / "below", 19), below) == "current"
    assert below.asked == []
    assert durations_upkeep.refresh_main(_loop_checkout(tmp_path / "reached", 20), reached) == "opened"
    assert reached.asked[-2:] == [("pr", "create"), ("pr", "merge")]


def test_the_upkeep_commits_the_times_of_mains_green_run(tmp_path: pathlib.Path) -> None:
    """Every test file has a time on the pushed branch, and a second look adds no pull request."""
    loop, github = _loop_checkout(tmp_path, 20), _GitHub()
    assert durations_upkeep.refresh_main(loop, github) == "opened"
    origin, branch = tmp_path / "origin", durations_upkeep.BRANCH
    times = json.loads(_git(origin, "show", f"{branch}:.test_durations"))
    assert len(times) == FILES
    assert times["tests/test_m0.py::test_a"] == 2.5
    assert _git(origin, "diff", "--name-only", "main", branch).split() == [".test_durations"]
    message = _git(origin, "log", "-1", "--format=%B", branch)
    assert "went from 20.0% to 0.0%" in " ".join(message.split())
    assert f"ci-run-{RUN}" in message
    assert durations_upkeep.refresh_main(loop, github) == "updated"
    assert github.asked.count(("pr", "create")) == 1
    assert _git(loop, "status", "--porcelain") == ""
    assert len(_git(loop, "worktree", "list").splitlines()) == 1


def test_without_a_green_run_nothing_is_pushed(tmp_path: pathlib.Path) -> None:
    loop = _loop_checkout(tmp_path, 30)
    assert durations_upkeep.refresh_main(loop, _GitHub(green=False)) == "no green run to read"
    assert durations_upkeep.BRANCH not in _git(tmp_path / "origin", "branch")


def test_a_refused_step_names_itself(tmp_path: pathlib.Path) -> None:
    with pytest.raises(RuntimeError, match="stopped at run list"):
        durations_upkeep.refresh_main(_loop_checkout(tmp_path, 20), lambda _args: (1, ""))


def test_ci_and_the_upkeep_share_one_branch() -> None:
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert f"branch={durations_upkeep.BRANCH}\n" in workflow
    assert ci_durations.REFRESH_SHARE == 0.20


def _watch(tmp_path: pathlib.Path, command: str, calls: int) -> str:
    """The watch's log after ``calls`` rounds of its step, with ``command`` as the look."""
    log = tmp_path / "watch.log"
    script = (
        f'LOG="{log}"; DEV_ORG_HOME="{tmp_path}"; DURATIONS_CMD="{command}"\n'
        'log() { echo "$*" >>"$LOG"; }\n'
        f'. "{ROOT}/scripts/night-watch-durations.sh"\n' + "refresh_test_times\n" * calls
    )
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    subprocess.run(["bash", "-eu", "-c", script], check=True, env=env)
    return log.read_text()


def test_the_night_watch_looks_once_an_hour(tmp_path: pathlib.Path) -> None:
    assert _watch(tmp_path, "echo looked", calls=3) == "looked\n"
    marker = tmp_path / ".config" / "dev-org" / "durations-last-run"
    marker.write_text(str(int(marker.read_text()) - 3600))
    assert _watch(tmp_path, "echo looked", calls=2) == "looked\nlooked\n"


def test_a_failed_look_is_logged_and_never_stops_the_watch(tmp_path: pathlib.Path) -> None:
    assert _watch(tmp_path, "false", calls=2) == "test times refresh failed (reason in this log)\n"


def test_every_round_of_the_night_watch_takes_the_step() -> None:
    watch = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8")
    assert '. "$SCRIPT_DIR/night-watch-durations.sh"' in watch
    rounds = watch.rsplit("\nwhile true; do\n", 1)[1]
    assert "\n    refresh_test_times\n" in rounds
    step = (ROOT / "scripts" / "night-watch-durations.sh").read_text(encoding="utf-8")
    assert "uv run python scripts/durations_upkeep.py" in step


def test_the_upkeep_never_moves_the_checkouts_view_of_main(tmp_path: pathlib.Path) -> None:
    """The look reads the newest main, but the checkout's ``origin/main`` stays where it was.

    On 29.12 the hourly look fetched main into the rig while a fresh loop sat at
    its start guard; the guard then saw an ``origin/main`` newer than its own
    commit and refused a loop that had just started on the newest code.
    """
    loop = _loop_checkout(tmp_path, 20)
    seen = _git(loop, "rev-parse", "origin/main")
    pusher = tmp_path / "pusher"
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin"), str(pusher))
    (pusher / "later.txt").write_text("merged after the loop started\n")
    _git(pusher, "add", ".")
    _git(pusher, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "later")
    _git(pusher, "push", "-q", "origin", "main")
    assert durations_upkeep.refresh_main(loop, _GitHub()) == "opened"
    assert _git(loop, "rev-parse", "origin/main") == seen
    origin, branch = tmp_path / "origin", durations_upkeep.BRANCH
    assert _git(origin, "diff", "--name-only", "main", branch).split() == [".test_durations"]
