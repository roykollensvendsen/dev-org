"""The hub's log has a second place: copied as written, rebuildable (DEL-R60).

t-GH-782: the first proof of ADR-DEV-030 — one hub for a small test project
on another machine, with its own log store, delivering an issue with the
laptop off, with the log copied to a second place as it is written and
``reconstruct`` rebuilding the log from the copy. Three mechanisms are
proved here:

- :class:`~dev_org.state.replica.ReplicaLog` copies each written event to a
  second file the moment the store has written it, so the copy matches the
  log line for line.
- :func:`~dev_org.state.replica.reconstruct_from_replica` rebuilds a lost
  log store from such a copy, idempotently, never deleting anything.
- ``dev-org init --hub`` sets up a hub for one project with its own folders,
  and the seamed loop of GEN-R44 delivers that project's issue into the
  hub's own log while the laptop's folders are never touched.

The last test is the thin whole: the shop's issue #11 is picked and taken to
a closed PR inside the hub's own world, its events land in the hub's log and
in the replica, and after the hub's log is lost, ``reconstruct`` rebuilds it
from the copy.
"""

from __future__ import annotations

import json
import os
import subprocess
import types
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.log import FileLogStore, LogRecord, make_record
from dev_org.gateway.board_dir import BOARD_DIR_ENV
from dev_org.gateway.clock import CLOCK_ENV
from dev_org.gateway.engine_script import SCRIPT_ENV
from dev_org.gateway.github_dir import GITHUB_DIR_ENV
from dev_org.state import replica as replica_module

if TYPE_CHECKING:
    import pathlib

DAY = "2026-12-02"


def cet(hour: int, minute: int, second: int) -> str:
    """One of the story's times, in the zone the story is written in."""
    return f"{DAY}T{hour:02d}:{minute:02d}:{second:02d}+01:00"


def _git(cwd: pathlib.Path | None, *args: str) -> str:
    """Run git and require it to succeed; the fixture's own plumbing."""
    command = ["git", *args] if cwd is None else ["git", "-C", str(cwd), *args]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, f"git {args} failed: {done.stderr}"
    return done.stdout


def _records(store: FileLogStore) -> list[LogRecord]:
    """The store's records, oldest first."""
    store.torn_tail_dropped = False
    return store.read_all()


def event_ids(path: pathlib.Path) -> list[str]:
    """Every event id in a log or replica file, in order (torn tail skipped)."""
    if not path.is_file():
        return []
    ids: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            ids.append(str(json.loads(line)["event_id"]))
        except ValueError, KeyError:
            continue  # a torn tail a kill left mid-write (LOG-R32)
    return ids


def write_pr_checks(github_dir: pathlib.Path, number: int, passed: int) -> None:
    """The test writes the result of each check, as the story's timeline gives it."""
    path = github_dir / "pulls" / f"{number}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["statusCheckRollup"] = [
        {"name": f"check-{i}", "conclusion": "SUCCESS", "status": "COMPLETED"} for i in range(passed)
    ]
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# -- the mirror and the rebuild, on their own --------------------------------


def test_the_log_is_copied_to_a_second_place_as_it_is_written(tmp_path: pathlib.Path) -> None:
    """DEL-R60: every event reaches the second file the moment the store has it."""
    hub = tmp_path / "hub"
    second_place = tmp_path / "second-place"
    store = FileLogStore(hub / "log", under_test=False)
    mirror = replica_module.ReplicaLog(store, second_place)
    first = mirror.append(
        make_record(
            "delivery.picked",
            "example/shop",
            {"title": "Make the cart honest", "priority": 1, "reason": "it is next"},
        )
    )
    second = mirror.append(
        make_record("source.lost", "example/shop", {"source": "github", "error": "timeout"})
    )
    # The store file and the second file hold the same lines, in the same order.
    assert store.store_path.read_text(encoding="utf-8") == mirror.replica_path.read_text(encoding="utf-8")
    # Both records are in the copy, with the seq and recorded time the store wrote.
    assert event_ids(mirror.replica_path) == [first.event_id, second.event_id]
    copied = [json.loads(line) for line in mirror.replica_path.read_text(encoding="utf-8").splitlines()]
    assert copied[0]["seq"] == 1
    assert copied[1]["seq"] == 2
    assert copied[0]["recorded_at"] == first.recorded_at
    assert mirror.mirror_failures == 0


def test_a_second_place_that_refuses_is_counted_and_never_stops_the_log(
    tmp_path: pathlib.Path,
) -> None:
    """A28: a copy failure never fails the delivery it reports on."""
    store = FileLogStore(tmp_path / "hub" / "log", under_test=False)
    mirror = replica_module.ReplicaLog(store, tmp_path / "second-place")
    # The replica file is a directory, so opening it for append fails: the
    # event is still stored, and the failure is counted, not raised.
    mirror.replica_path.mkdir(parents=True)
    stored = mirror.append(
        make_record("source.lost", "example/shop", {"source": "github", "error": "timeout"})
    )
    assert stored.event_id
    assert len(_records(store)) == 1
    assert mirror.mirror_failures == 1


def test_reconstruction_rebuilds_a_lost_log_from_the_second_copy(
    tmp_path: pathlib.Path,
) -> None:
    """After a loss, the copy restores the log, idempotently and add-only."""
    hub = tmp_path / "hub"
    second_place = tmp_path / "second-place"
    store = FileLogStore(hub / "log", under_test=False)
    mirror = replica_module.ReplicaLog(store, second_place)
    records = [
        mirror.append(
            make_record(
                "delivery.picked",
                "example/shop",
                {"title": "Make the cart", "priority": 1, "reason": "it is next"},
            )
        ),
        mirror.append(make_record("source.lost", "example/shop", {"source": "github", "error": "timeout"})),
        mirror.append(
            make_record(
                "delivery.started",
                "example/shop",
                {
                    "engine": "opencode",
                    "model": "test/model",
                    "node": "local",
                    "branch": "devorg/11-make-the-cart",
                    "of": 3,
                    "failures": 0,
                    "ends_by": "2026-12-02T09:30:00Z",
                    "kept": {"commits": 0, "uncommitted_files": 0},
                },
            )
        ),
    ]
    before = event_ids(hub / "log" / "events.jsonl")
    assert before == event_ids(second_place / "events.jsonl")
    # The hub's machine vanished: its log file is gone.
    store.store_path.unlink(missing_ok=True)
    reset = FileLogStore(hub / "log", under_test=False)
    assert reset.read_all() == []
    # The second copy rebuilds the log; twice appends nothing.
    appended = replica_module.reconstruct_from_replica(second_place / "events.jsonl", reset.store_path)
    assert appended == len(records)
    assert event_ids(hub / "log" / "events.jsonl") == [r.event_id for r in records]
    again = replica_module.reconstruct_from_replica(second_place / "events.jsonl", reset.store_path)
    assert again == 0
    assert event_ids(hub / "log" / "events.jsonl") == [r.event_id for r in records]
    # Nothing was ever deleted: a store ahead of the copy loses nothing either.
    grown = FileLogStore(hub / "log", under_test=False)
    grown.append(make_record("source.lost", "example/shop", {"source": "github", "error": "timeout"}))
    ahead = event_ids(hub / "log" / "events.jsonl")
    assert replica_module.reconstruct_from_replica(second_place / "events.jsonl", grown.store_path) == 0
    assert event_ids(hub / "log" / "events.jsonl") == ahead


def test_reconstruction_reads_only_whole_lines(tmp_path: pathlib.Path) -> None:
    """A torn tail in the copy is left out, not trusted as a record (LOG-R32)."""
    hub = tmp_path / "hub"
    second_place = tmp_path / "second-place"
    store = FileLogStore(hub / "log", under_test=False)
    mirror = replica_module.ReplicaLog(store, second_place)
    mirror.append(make_record("source.lost", "example/shop", {"source": "github", "error": "timeout"}))
    with mirror.replica_path.open("a", encoding="utf-8") as handle:
        handle.write('{"schema": "dev-org.event.v1", "event_id": "ev-')
    # The hub's machine vanished; the store is gone with it, and the copy
    # holds one whole line plus a torn tail a kill left mid-mirror.
    store.store_path.unlink(missing_ok=True)
    appended = replica_module.reconstruct_from_replica(mirror.replica_path, store.store_path)
    assert appended == 1
    assert event_ids(store.store_path) == event_ids(mirror.replica_path)


# -- dev-org init --hub: one project, its own log store ----------------------


def test_init_hub_sets_up_one_project_with_its_own_log_store(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: init --hub makes a hub folder with its own log store and marker."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    hub = tmp_path / "hub"
    board = tmp_path / "board"
    replica = tmp_path / "second-place"
    assert (
        cli.main(
            [
                "init",
                "--hub",
                str(hub),
                "--project",
                "example/shop",
                "--repo",
                f"local:{board}",
                "--replica",
                str(replica),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "dev-org init: hub ready for example/shop" in out
    assert f"{hub / 'log' / 'events.jsonl'}" in out
    assert f"{replica / 'events.jsonl'}" in out
    assert f"local:{board}" in out
    # The hub's own folders and the second place exist.
    assert (hub / "log").is_dir()
    assert (hub / "state").is_dir()
    assert (hub / "config").is_dir()
    assert replica.is_dir()
    marker = json.loads((hub / "hub.json").read_text(encoding="utf-8"))
    assert marker["schema"] == "dev-org.hub.v1"
    assert marker["project"] == "example/shop"
    assert marker["repo"] == f"local:{board}"
    assert marker["replica"] == str(replica)
    # Re-running with the same project is the same setup, and idempotent.
    assert (
        cli.main(
            [
                "init",
                "--hub",
                str(hub),
                "--project",
                "example/shop",
                "--repo",
                f"local:{board}",
                "--replica",
                str(replica),
            ]
        )
        == 0
    )
    # A different project on the same hub is refused (DEL-R9).
    assert cli.main(["init", "--hub", str(hub), "--project", "other/project"]) == 1
    refused = capsys.readouterr().err
    assert "already serves example/shop" in refused
    # Plain init stays the startup contract, not built yet (issue #4).
    assert cli.main(["init"]) == 5


# -- the thin whole: the hub delivers, its log is copied, and rebuilt -------

# The shop project the story's issues change (the fixture of GEN-R44).

CART_ORIG = """\
def cart_total(cart):
    return sum(line["price"] * line["qty"] for line in cart["lines"])
"""

CART_V1 = """\
FREE_SHIPPING_AT = 500


def cart_total(cart):
    total = sum(line["price"] * line["qty"] for line in cart["lines"])
    if total and total < FREE_SHIPPING_AT:
        total += 4900
    return total
"""

HTML_ORIG = "<ul>{% for line in lines %}<li>{{ line.name }}</li>{% endfor %}</ul>\n"
HTML_V1 = HTML_ORIG + "<p>Shipping: {{ shipping }}</p>\n"

TEST_ORIG = """\
def test_cart_total():
    assert cart_total({"lines": []}) == 0
"""

TEST_V1 = (
    TEST_ORIG
    + """

def test_cart_total_includes_shipping():
    assert cart_total({"lines": [{"price": 100, "qty": 1}]}) == 5000
"""
)


def _patch(repo: pathlib.Path, path: str, base: str, new: str) -> str:
    """One unified diff of a tracked file, as ``git apply`` expects it."""
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(base, encoding="utf-8")
    _git(repo, "add", "--", path)
    target.write_text(new, encoding="utf-8")
    diff = _git(repo, "diff", "--", path)
    _git(repo, "reset", "--", path)
    _git(repo, "checkout", "--", path)
    return diff


@pytest.fixture
def hub_seam(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    """A hub for the shop on its own folders, with the seam world around it."""
    root = tmp_path
    hub = root / "hub"
    state = hub / "state"
    config = hub / "config"
    log_dir = hub / "log"
    second_place = root / "second-place"
    for folder in (state, config, log_dir, second_place):
        folder.mkdir(parents=True)
    board_dir = root / "board"
    github_dir = root / "github"
    engine_dir = root / "engine"
    repo = root / "repo"
    home = root / "home"
    for folder in (board_dir, github_dir, engine_dir, repo, home):
        folder.mkdir()
    (board_dir / "issues").mkdir()
    (github_dir / "pulls").mkdir()

    monkeypatch.setenv("HOME", str(home))

    # The project as a real git repository: example/shop, main before the story.
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "dev-org test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "shop" / "templates").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "shop" / "cart.py").write_text(CART_ORIG, encoding="utf-8")
    (repo / "shop" / "templates" / "cart.html").write_text(HTML_ORIG, encoding="utf-8")
    (repo / "tests" / "test_cart.py").write_text(TEST_ORIG, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: The shop before the story")

    # The bare remote: remote.git holds main, so pushes and merges land there.
    remote = github_dir / "remote.git"
    _git(None, "init", "--bare", "-b", "main", str(remote))
    _git(repo, "push", str(remote), "main")

    # The board folder: #11 as gh issue view prints it, following the slice
    # grammar so the loop's own parser reads it.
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
                    "- [ ] The cart total includes shipping\n"
                    "- [ ] The cart page shows the shipping line\n\n"
                    "## Depends on\n\n"
                    "- nothing\n\n"
                    "## Expected files\n\n"
                    "- shop/cart.py\n- shop/templates/cart.html\n- tests/test_cart.py\n"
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
    (board_dir / "project.json").write_text(
        json.dumps(
            {
                "project": "example/shop",
                "stamp": cet(8, 31, 0),
                "cards": [{"number": 11, "column": "Ready", "now": "○ ready"}],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Two pull requests already exist, so #11's is #21.
    for number, branch, draft in ((19, "devorg/16-orders-export", True), (20, "fix/human-thing", False)):
        (github_dir / "pulls" / f"{number}.json").write_text(
            json.dumps(
                {
                    "number": number,
                    "title": f"PR #{number}",
                    "body": "",
                    "headRefName": branch,
                    "isDraft": draft,
                    "labels": [],
                    "state": "OPEN",
                    "comments": [],
                    "statusCheckRollup": [],
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    # The engine script of GEN-E19, and the patches its edits name beside it.
    patches = {
        "11-1/a.diff": _patch(repo, "shop/cart.py", CART_ORIG, CART_V1),
        "11-1/b.diff": _patch(repo, "shop/templates/cart.html", HTML_ORIG, HTML_V1),
        "11-1/c.diff": _patch(repo, "tests/test_cart.py", TEST_ORIG, TEST_V1),
    }
    for name, diff in patches.items():
        (engine_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (engine_dir / name).write_text(diff, encoding="utf-8")
    script_lines = [json.dumps({"schema": "dev-org.engine-script.v1"})]
    steps = [
        ("edit", {"patch": "11-1/a.diff"}, "08:01:30"),
        ("edit", {"patch": "11-1/b.diff"}, "08:03:15"),
        ("edit", {"patch": "11-1/c.diff"}, "08:04:50"),
        ("commit", {"message": "feat: Add shipping to the cart total"}, "08:06:40"),
        (
            "end",
            {
                "report": "11-1/report.json",
                "used": {"engine_s": 643, "tokens": 41000, "money": {"amount": "0.12", "currency": "USD"}},
            },
            "08:10:50",
        ),
    ]
    for do, extra, at in steps:
        script_lines.append(json.dumps({"issue": 11, "attempt": 1, "at": f"{DAY}T{at}Z", "do": do, **extra}))
    (engine_dir / "script.jsonl").write_text("\n".join(script_lines) + "\n", encoding="utf-8")

    # The hub runs on its own folders: state, config, log, and the second
    # place, with the seam world around them (GEN-R44).
    monkeypatch.setenv(BOARD_DIR_ENV, str(board_dir))
    monkeypatch.setenv(GITHUB_DIR_ENV, str(github_dir))
    monkeypatch.setenv(SCRIPT_ENV, str(engine_dir / "script.jsonl"))
    monkeypatch.setenv("DEVORG_STATE_DIR", str(state))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(config))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(log_dir))
    monkeypatch.setenv(replica_module.REPLICA_ENV, str(second_place))
    monkeypatch.setenv(CLOCK_ENV, cet(9, 0, 5))

    return types.SimpleNamespace(
        root=root,
        hub=hub,
        state=state,
        config=config,
        log_dir=log_dir,
        second_place=second_place,
        board_dir=board_dir,
        github_dir=github_dir,
        engine_dir=engine_dir,
        repo=repo,
    )


def look(hub_seam: types.SimpleNamespace, when: str) -> int:
    """One ``dev-org start --once`` at the clock's time (CLI-R39)."""
    os.environ[CLOCK_ENV] = when
    return cli.main(["start", "--once", "--workspace", str(hub_seam.repo)])


def test_a_hub_delivers_an_issue_with_the_laptop_off_and_survives_a_loss(
    hub_seam: types.SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC2+AC3: the shop's issue is delivered into the hub's own log, copied and rebuilt.

    The laptop's folders are never touched (HOME is the test's own); the hub
    is the whole of dev-org's world on this machine. Its log holds the
    delivery, the second place is written alongside it line for line, and
    after the hub's log is lost, ``reconstruct`` rebuilds it from the copy.
    """
    # One look picks #11 and starts its attempt, in the hub's own log.
    assert look(hub_seam, cet(9, 0, 5)) == 0
    # The next look plays the engine's steps, and the checks turn the PR green.
    look(hub_seam, cet(9, 12, 5))
    write_pr_checks(hub_seam.github_dir, 21, 6)
    assert look(hub_seam, cet(9, 20, 2)) == 0

    log_file = hub_seam.log_dir / "events.jsonl"
    replica_file = hub_seam.second_place / "events.jsonl"
    chain = ["delivery.picked", "delivery.started", "issue.closed"]
    events_in = {
        name: [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        for name in ("log",)
    }
    events_in["replica"] = [
        json.loads(line) for line in replica_file.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    kinds = [e["event_type"] for e in events_in["log"]]
    for name in chain:
        assert name in kinds, f"the hub's log lacks {name}: {kinds}"
    assert kinds[-1] == "cleanup.done"
    # The second copy holds the very same events, as they were written.
    assert events_in["replica"] == events_in["log"]
    lost_ids = [e["event_id"] for e in events_in["log"]]
    assert len(lost_ids) == len(set(lost_ids))

    # The hub's machine vanishes: its log file is gone with it.
    log_file.unlink(missing_ok=True)
    assert not log_file.exists()
    # reconstruct rebuilds the log from the second copy, idempotently.
    assert cli.main(["reconstruct", "--from-replica", str(replica_file)]) == 0
    assert event_ids(log_file) == lost_ids
    assert "appended" in capsys.readouterr().out
    assert cli.main(["reconstruct", "--from-replica", str(replica_file)]) == 0
    assert "already holds everything" in capsys.readouterr().out
    # The log view reads the rebuilt log: the delivery is back in the hub's log.
    assert event_ids(log_file) == lost_ids
    store = FileLogStore(hub_seam.log_dir, under_test=False)
    rebuilt = [r.event_type for r in store.read_all() if r.issue == 11]
    assert rebuilt[0] == "delivery.picked"
    assert rebuilt[-1] == "cleanup.done"
    assert cli.main(["log", "11"]) == 0
    assert "shipping" in capsys.readouterr().out.lower()
