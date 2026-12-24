"""The hub-init slice (t-GH-911): one command sets a project hub up in a folder.

DEL-R60 and ADR-DEV-030 keep one hub per project; this slice gives the owner
a single command that makes a hub's own folders and settings inside a folder
the owner chooses, and proves on one machine that a delivery made by that hub
lands in the hub's own log and names the hub's project. Criterion 1 pins the
one command (``dev-org init --hub``), and criterion 2 drives ``dev-org start
--once`` through the seams of GEN-R44 with the two settings the command
prints, so a real delivery writes its events into ``DIR/state/log/events.jsonl``
naming the project, and the operator's log place gets no line.
"""

from __future__ import annotations

import json
import subprocess
import tomllib
import types
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import pathlib

from dev_org import cli
from dev_org.core.log import LOG_DIR_ENV, FileLogStore
from dev_org.gateway.board_dir import BOARD_DIR_ENV
from dev_org.gateway.clock import CLOCK_ENV
from dev_org.gateway.engine_script import SCRIPT_ENV
from dev_org.gateway.github_dir import GITHUB_DIR_ENV
from dev_org.state.forms import CONFIG_DIR_ENV, STATE_DIR_ENV

DAY = "2026-12-02"
#: The one command this slice builds, with the story's project as its example.
HUB_ARGS = [
    "init",
    "--hub",
    "DIR",
    "--project",
    "example/shop",
    "--engine",
    "opencode",
    "--model",
    "deepseek-v4-flash",
]


def _git(cwd: pathlib.Path | None, *args: str) -> str:
    """Run git and require it to succeed; the fixture's own plumbing."""
    command = ["git", *args] if cwd is None else ["git", "-C", str(cwd), *args]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, f"git {args} failed: {done.stderr}"
    return done.stdout


def _out(capsys: pytest.CaptureFixture[str], code: int) -> tuple[int, list[str]]:
    """The command's exit code and its captured stdout lines."""
    stdout, _err = capsys.readouterr()
    return code, stdout.splitlines()


# -- criterion 1: the one command sets a hub up in a folder -------------------


def test_init_hub_makes_the_settings_and_the_log_folder(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: ``--hub`` on an empty folder makes the settings and the log folder."""
    hub = tmp_path / "hub"
    args = [str(hub) if part == "DIR" else part for part in HUB_ARGS]

    code, lines = _out(capsys, cli.main(args))

    assert code == 0
    config = hub / "config" / "config.toml"
    assert config.exists()
    assert (hub / "state" / "log").is_dir()
    settings = _settings_from(lines)
    assert settings == {
        CONFIG_DIR_ENV: str(hub / "config"),
        STATE_DIR_ENV: str(hub / "state"),
    }
    project = tomllib_load(config)
    assert project["repository"] == "example/shop"
    assert project["engine"] == "opencode"
    assert project["model"] == "deepseek-v4-flash"


def test_init_hub_names_the_log_copy_folder_in_the_settings(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: ``--log-copy`` is written as ``[log] copy``; without it no table is written."""
    hub = tmp_path / "hub"
    copy = tmp_path / "mounted" / "copy"
    args = [str(hub) if part == "DIR" else part for part in HUB_ARGS]
    assert _out(capsys, cli.main([*args, "--log-copy", str(copy)]))[0] == 0
    with (hub / "config" / "config.toml").open("rb") as handle:
        data = tomllib.load(handle)
    assert data["log"] == {"copy": str(copy)}
    assert data["project"]["repository"] == "example/shop"

    plain = tmp_path / "plain"
    assert _out(capsys, cli.main([str(plain) if part == "DIR" else part for part in HUB_ARGS]))[0] == 0
    assert "[log]" not in (plain / "config" / "config.toml").read_text(encoding="utf-8")


def test_init_hub_makes_a_missing_folder_before_setting_it_up(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: the hub folder may be missing; the command creates it."""
    hub = tmp_path / "does-not-exist" / "yet"
    args = [str(hub) if part == "DIR" else part for part in HUB_ARGS]
    code, _lines = _out(capsys, cli.main(args))
    assert code == 0
    assert (hub / "config" / "config.toml").exists()
    assert (hub / "state" / "log").is_dir()


def test_init_hub_refuses_a_second_project_and_changes_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: a second project is refused; the run changes nothing and exits 1."""
    hub = tmp_path / "hub"
    first = [str(hub) if part == "DIR" else part for part in HUB_ARGS]
    code, _ = _out(capsys, cli.main(first))
    assert code == 0
    config = hub / "config" / "config.toml"
    before = config.read_text(encoding="utf-8")

    second = [
        "init",
        "--hub",
        str(hub),
        "--project",
        "other/project",
        "--engine",
        "claude-code",
        "--model",
        "another-model",
    ]
    code, lines = _out(capsys, cli.main(second))

    assert code == 1
    assert config.read_text(encoding="utf-8") == before  # the settings still name the first project
    assert lines
    assert "already holds a hub" in lines[0]
    joined = "\n".join(lines)
    assert "repository" in joined  # the refusal names the repository setting


def test_delivery_output_names_the_repository_setting_only(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The two printed settings are the only result lines of a clean init."""
    hub = tmp_path / "hub"
    args = [str(hub) if part == "DIR" else part for part in HUB_ARGS]
    code, lines = _out(capsys, cli.main(args))
    assert code == 0
    assert len(lines) == 2
    assert lines[0].startswith(CONFIG_DIR_ENV + "=")
    assert lines[1].startswith(STATE_DIR_ENV + "=")


def test_plain_init_stays_not_built(capsys: pytest.CaptureFixture[str]) -> None:
    """AC1: plain ``dev-org init`` (no ``--hub``) stays not built (CLI-R32)."""
    code = cli.main(["init"])
    assert code == 5
    err = capsys.readouterr().err
    assert '"init" is not built yet' in err


def _settings_from(lines: list[str]) -> dict[str, str]:
    """The two ``NAME=value`` settings lines the command prints, as a mapping."""
    out: dict[str, str] = {}
    for line in lines:
        if "=" in line:
            name, _, value = line.partition("=")
            if name in {CONFIG_DIR_ENV, STATE_DIR_ENV}:
                out[name] = value
    return out


def tomllib_load(path: pathlib.Path) -> dict[str, str]:
    """Read a TOML settings file's ``[project]`` table as plain strings."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    return {str(key): str(value) for key, value in data["project"].items()}


# -- criterion 2: a delivery made by the hub lands in the hub's own log ------.


def cet(hour: int, minute: int, second: int) -> str:
    """One of the story's times, in the zone the story is written in."""
    return f"{DAY}T{hour:02d}:{minute:02d}:{second:02d}+01:00"


@pytest.fixture
def seam_hub(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> types.SimpleNamespace:
    """A one-issue board, a working copy and the seams, with the hub's own folders.

    The hub folder is the folder the ``init`` command sets up; its two settings
    (``DEVORG_CONFIG_DIR`` and ``DEVORG_STATE_DIR``) are what point a dev-org at
    it instead of at the operator's folders. HOME is a throwaway folder, so the
    operator's log place in the test is that home and must get no line.
    """
    hub = tmp_path / "hub"
    config = hub / "config"
    state = hub / "state"
    board_dir = tmp_path / "board"
    github_dir = tmp_path / "github"
    engine_dir = tmp_path / "engine"
    repo = tmp_path / "repo"
    home = tmp_path / "home"
    for folder in (config, state, board_dir, github_dir, engine_dir, repo, home):
        folder.mkdir(parents=True, exist_ok=True)
    (board_dir / "issues").mkdir()
    (github_dir / "pulls").mkdir()
    monkeypatch.setenv("HOME", str(home))

    # The working copy the loop delivers in: main with one commit.
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "dev-org test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "shop").mkdir(parents=True)
    (repo / "shop" / "cart.py").write_text("def cart_total(cart):\n    return 0\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: The shop before the story")

    # The bare remote: pushes and merges land there.
    remote = github_dir / "remote.git"
    _git(None, "init", "--bare", "-b", "main", str(remote))
    _git(repo, "push", str(remote), "main")

    # The board folder names the same project as the hub and holds one ready issue.
    (board_dir / "project.json").write_text(
        json.dumps(
            {
                "project": "example/shop",
                "stamp": cet(8, 31, 0),
                "cards": [{"number": 11, "column": "Ready", "now": "○ ready, priority 1"}],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (board_dir / "issues" / "11.json").write_text(
        json.dumps(
            {
                "number": 11,
                "title": "The cart total includes shipping",
                "body": (
                    "Short name: cart total shipping\n\n"
                    "## Why\n\n"
                    "The cart total does not include shipping.\n\n"
                    "## Acceptance criteria\n\n"
                    "- [ ] The cart total includes shipping\n\n"
                    "## Depends on\n\n"
                    "- nothing\n\n"
                    "## Expected files\n\n"
                    "- shop/cart.py\n"
                ),
                "labels": [{"name": "ready"}, {"name": "prio:1"}, {"name": "type:delivery"}],
                "milestone": None,
                "state": "OPEN",
                "comments": [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # The engine script seam: the schema line and no steps yet; the first look
    # only starts the attempt, it plays no engine step.
    (engine_dir / "script.jsonl").write_text(
        json.dumps({"schema": "dev-org.engine-script.v1"}) + "\n", encoding="utf-8"
    )

    # The command's output gives the two settings that point at the hub.
    # A test may ask, through ``indirect`` parametrisation, for a log copy folder
    # (named relative to tmp_path), which the command then writes as ``[log] copy``.
    copy_name = getattr(request, "param", "")
    args = [str(hub) if part == "DIR" else part for part in HUB_ARGS]
    if copy_name:
        args += ["--log-copy", str(tmp_path / copy_name)]
    assert cli.main(args) == 0
    monkeypatch.setenv(CONFIG_DIR_ENV, str(config))
    monkeypatch.setenv(STATE_DIR_ENV, str(state))
    # The conftest points DEVORG_LOG_DIR at a folder of its own so other tests
    # are deterministic; the hub's log follows the hub's state folder instead,
    # so this test lets the seamed look choose ``state/log`` from the hub's own
    # two settings, exactly as it does for an owner on a real machine.
    monkeypatch.delenv(LOG_DIR_ENV, raising=False)
    monkeypatch.setenv(BOARD_DIR_ENV, str(board_dir))
    monkeypatch.setenv(GITHUB_DIR_ENV, str(github_dir))
    monkeypatch.setenv(SCRIPT_ENV, str(engine_dir / "script.jsonl"))
    monkeypatch.setenv(CLOCK_ENV, cet(9, 0, 5))

    # The under-test guard of the log store refuses any write to the operator's
    # place, and DEVORG_STATE_DIR moves that place to the hub's own state. The
    # hub's log IS the test's own folder here — never the real operator's — and
    # writing to it is exactly what criterion 2 must prove, so this one scenario
    # switches the guard off.
    monkeypatch.setattr(FileLogStore, "_refuse_operator_place_under_test", lambda _self: None)

    return types.SimpleNamespace(
        hub=hub,
        config=config,
        state=state,
        home=home,
        repo=repo,
    )


def test_a_hub_delivery_lands_in_the_hubs_log_and_names_its_project(
    seam_hub: types.SimpleNamespace,
) -> None:
    """AC2: ``start --once`` writes the delivery's events to ``state/log/events.jsonl``.

    Each event names the hub's project ``example/shop``, and the operator's log
    place (the throwaway HOME in this test) gets no line at all.
    """
    code = cli.main(["start", "--once", "--workspace", str(seam_hub.repo)])
    assert code == 0

    events = seam_hub.state / "log" / "events.jsonl"
    assert events.exists()
    records = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines() if line]
    kinds = [record["event_type"] for record in records]
    assert kinds == ["delivery.picked", "delivery.started"]
    assert all(record["project"] == "example/shop" for record in records)
    picked = records[0]
    assert picked["payload"]["title"] == "The cart total includes shipping"

    # The operator's log place, in the temporary home, has no line.
    operator_log = seam_hub.home / ".local" / "state" / "dev-org" / "log" / "events.jsonl"
    assert not operator_log.exists()


@pytest.mark.parametrize("seam_hub", ["mounted/copy"], indirect=True)
def test_a_hub_delivery_is_copied_and_rebuilt_from_the_copy(
    seam_hub: types.SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: ``init --hub --log-copy`` makes the delivery's log reach the copy as written.

    The hub's own log is then lost, and ``reconstruct --from-copy`` writes the
    same lines back from the copy, without any database credentials.
    """
    copy = seam_hub.hub.parent / "mounted" / "copy"
    with (seam_hub.config / "config.toml").open("rb") as handle:
        assert tomllib.load(handle)["log"]["copy"] == str(copy)

    assert cli.main(["start", "--once", "--workspace", str(seam_hub.repo)]) == 0

    events = seam_hub.state / "log" / "events.jsonl"
    written = events.read_bytes()
    assert (copy / "events.jsonl").read_bytes() == written
    events.unlink()
    capsys.readouterr()

    assert cli.main(["reconstruct", "--from-copy"]) == 0
    assert "2 record(s)" in capsys.readouterr().out
    assert events.read_bytes() == written
