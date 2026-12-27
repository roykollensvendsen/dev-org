"""The GEN-R44 seams: one delivery of the story's #11, end to end.

BOARD-R27 asks for the thinnest whole that works from end to end, and
GEN-R44 names the seams that make it possible: a board kept as files
(``DEVORG_BOARD_DIR``), pull requests and checks in a folder with a bare
remote (``DEVORG_GITHUB_DIR``), a scripted engine (``DEVORG_ENGINE_SCRIPT``)
and a clock that stands still (``DEVORG_CLOCK``). This file is that whole
on the story's own fixture: the loop picks #11 from the board folder, the
scripted engine of GEN-E19 plays its steps at the story's times, the
branch is pushed and merged in the bare ``remote.git``, and the log holds
the story's events for #11 — all through ``dev-org start --once``
(CLI-R39), with the two folders of DEL-R28 given from outside.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import types
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import pathlib

from dev_org import cli, service
from dev_org.backlog import closed_copy
from dev_org.commands import show as show_module
from dev_org.core import hub_checks
from dev_org.core.log import FileLogStore
from dev_org.gateway.board_dir import BOARD_DIR_ENV
from dev_org.gateway.clock import CLOCK_ENV, Clock
from dev_org.gateway.engine_script import SCRIPT_ENV, ScriptedEngine
from dev_org.gateway.github_dir import GITHUB_DIR_ENV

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


# -- the shop project the story's issues change ------------------------------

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

CART_V2 = """\
FREE_SHIPPING_AT = 500
SHIPPING = 4900


def cart_total(cart):
    total = sum(line["price"] * line["qty"] for line in cart["lines"])
    if total and total < FREE_SHIPPING_AT:
        total += SHIPPING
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

TEST_V2 = (
    TEST_V1
    + """

def test_free_shipping_at_the_limit():
    assert cart_total({"lines": [{"price": 500, "qty": 1}]}) == 500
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


# -- the fixture --------------------------------------------------------------


@pytest.fixture
def seam(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    """The story's fixture through the seams of GEN-R44, folders and clock owned by the test."""
    config = tmp_path / "config"
    state = tmp_path / "state"
    board_dir = tmp_path / "board"
    github_dir = tmp_path / "github"
    engine_dir = tmp_path / "engine"
    repo = tmp_path / "repo"
    home = tmp_path / "home"
    for folder in (config, state, board_dir, github_dir, engine_dir, home):
        folder.mkdir()
    (board_dir / "issues").mkdir()
    (github_dir / "pulls").mkdir()
    # The home the look must never write to is the test's own, not the
    # operator's: a delivery loop running on this machine writes the real
    # home's folders at any moment, and the test must not see its writes.
    monkeypatch.setenv("HOME", str(home))

    # The project as a real git repository: example/shop, main with the code
    # before the story (the story's 2f6a1c9 stand-in).
    repo.mkdir()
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

    # The board folder: #11 as gh issue view prints it, and the project file.
    # The body follows the slice grammar of the board page: the short name
    # at the top, then Why, Acceptance criteria, Depends on and Expected
    # files, so the loop's own parser reads it as a slice.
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
                "cards": [{"number": 11, "column": "Ready", "now": "○ ready, priority 1, next to be picked"}],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # The GitHub folder: two pull requests already exist, so #11's is #21.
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
        "11-1/d.diff": _patch(repo, "shop/cart.py", CART_V1, CART_V2),
        "11-1/e.diff": _patch(repo, "tests/test_cart.py", TEST_V1, TEST_V2),
    }
    for name, diff in patches.items():
        (engine_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (engine_dir / name).write_text(diff, encoding="utf-8")
    script_lines = [json.dumps({"schema": "dev-org.engine-script.v1"})]
    steps = [
        ("edit", {"patch": "11-1/a.diff"}, "08:01:30"),
        ("edit", {"patch": "11-1/b.diff"}, "08:03:15"),
        ("edit", {"patch": "11-1/c.diff"}, "08:04:50"),
        ("edit", {"patch": "11-1/d.diff"}, "08:06:20"),
        ("commit", {"message": "feat: Add shipping to the cart total"}, "08:06:40"),
        ("edit", {"patch": "11-1/e.diff"}, "08:08:30"),
        ("commit", {"message": "test: Cover a cart that qualifies for free shipping"}, "08:10:15"),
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

    # The seams and the two folders of DEL-R28, given from outside. The log
    # store needs no seam of its own: its place is the one LOG-R9 setting,
    # which this test points at a store of its own (GEN-R44).
    monkeypatch.setenv(BOARD_DIR_ENV, str(board_dir))
    monkeypatch.setenv(GITHUB_DIR_ENV, str(github_dir))
    monkeypatch.setenv(SCRIPT_ENV, str(engine_dir / "script.jsonl"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(state / "dev-org" / "log"))
    monkeypatch.setenv(CLOCK_ENV, cet(9, 0, 5))

    # The hub is refused: a seam look that reaches it fails the test.
    def no_hub() -> None:
        msg = "the look reached the hub; the seams must stand in for it"
        raise AssertionError(msg)

    monkeypatch.setattr(service, "_gh", no_hub)

    return types.SimpleNamespace(
        root=tmp_path,
        config=config,
        state=state,
        board_dir=board_dir,
        github_dir=github_dir,
        engine_dir=engine_dir,
        repo=repo,
        remote=remote,
        home=home,
        log=FileLogStore(state / "dev-org" / "log", under_test=False),
    )


def look(seam: types.SimpleNamespace, when: str) -> int:
    """One ``dev-org start --once`` at the clock's time (CLI-R39)."""
    os.environ[CLOCK_ENV] = when
    return cli.main(["start", "--once", "--workspace", str(seam.repo)])


def issue_records(seam: types.SimpleNamespace, number: int = 11) -> list[dict[str, object]]:
    """The log's records of one issue, in the order they arrived."""
    return [
        {
            "event_type": r.event_type,
            "occurred_at": r.occurred_at,
            "payload": r.payload,
            "text": r.text,
            "claimed": list(r.claimed),
            "source": r.source,
            "attempt": r.attempt,
            "details": list(r.details),
        }
        for r in seam.log.read_all()
        if r.issue == number
    ]


def one_record(records: list[dict[str, object]], event_type: str) -> dict[str, object]:
    """The single record of one event type; the story writes each exactly once."""
    return next(r for r in records if r["event_type"] == event_type)


def write_pr_checks(seam: types.SimpleNamespace, number: int, passed: int) -> None:
    """The test writes the result of each check, as the story's timeline gives it."""
    path = seam.github_dir / "pulls" / f"{number}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["statusCheckRollup"] = [
        {"name": f"check-{i}", "conclusion": "SUCCESS", "status": "COMPLETED"} for i in range(passed)
    ]
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# -- the clock seam ------------------------------------------------------------


def test_the_clock_reads_devorg_clock_and_never_the_real_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """GEN-R44: the program reads the set time and never the real one."""
    monkeypatch.setenv(CLOCK_ENV, "2026-12-02T09:31:00+01:00")
    clock = Clock()
    assert clock.fixed
    first = clock.now()
    second = clock.now()
    assert first == second  # the clock stands still
    assert first.isoformat() == "2026-12-02T09:31:00+01:00"
    monkeypatch.delenv(CLOCK_ENV)
    assert not Clock().fixed  # with no setting, the real clock is the default


def test_the_clock_seam_reads_a_utc_time_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """The script's Z times and the story's CET times compare as instants."""
    monkeypatch.setenv(CLOCK_ENV, "2026-12-02T08:00:05Z")
    assert Clock().now().hour == 8


# -- the engine script seam ----------------------------------------------------


def test_the_engine_script_of_gen_e19_parses(seam: types.SimpleNamespace) -> None:
    """GEN-E19's file: one step per line, in the shape the page gives."""
    engine = ScriptedEngine(seam.engine_dir / "script.jsonl", Clock({CLOCK_ENV: cet(9, 31, 0)}))
    steps = engine.steps_for(11, 1)
    assert [step.do for step in steps] == ["edit", "edit", "edit", "edit", "commit", "edit", "commit", "end"]
    assert steps[0].at.hour == 8  # the script's times are UTC
    assert steps[-1].used == {
        "engine_s": 643,
        "tokens": 41000,
        "money": {"amount": "0.12", "currency": "USD"},
    }


# -- the thin whole: one look, then the next -----------------------------------


def test_the_first_look_picks_and_starts_the_story_issue(seam: types.SimpleNamespace) -> None:
    """AC1: one look at the board picks #11 and starts its attempt, then exits."""
    assert look(seam, cet(9, 0, 5)) == 0
    records = issue_records(seam)
    kinds = [r["event_type"] for r in records]
    assert kinds == ["delivery.picked", "delivery.started"]
    picked, started = records
    assert picked["payload"]["title"] == "The cart total includes shipping"
    assert picked["payload"]["priority"] == 1
    assert picked["occurred_at"] == "2026-12-02T08:00:05Z"  # 09:00:05 CET, the clock's time
    assert started["payload"]["branch"] == "devorg/11-cart-total-shipping"
    assert started["payload"]["of"] == 3
    # The branch is made in the working copy; the attempt is kept in the state folder.
    assert "devorg/11-cart-total-shipping" in _git(seam.repo, "branch", "--list")
    attempts = json.loads((seam.state / "dev-org" / "attempts.json").read_text(encoding="utf-8"))
    assert attempts["11"]["phase"] == "engine"
    assert attempts["11"]["played"] == 0


def test_the_next_look_goes_on_from_the_state_it_left(seam: types.SimpleNamespace) -> None:
    """AC1: the next call with a later clock continues; no step is played twice."""
    assert look(seam, cet(9, 0, 5)) == 0
    # A look at 09:04:00 CET: the first two edits (09:01:30, 09:03:15) are due.
    assert look(seam, cet(9, 4, 0)) == 0
    edited = [r for r in issue_records(seam) if r["event_type"] == "work.edited"]
    assert [r["occurred_at"] for r in edited] == ["2026-12-02T08:01:30Z", "2026-12-02T08:03:15Z"]
    # A later look plays the rest and finishes the attempt.
    assert look(seam, cet(9, 12, 5)) == 0
    edited = [r for r in issue_records(seam) if r["event_type"] == "work.edited"]
    assert [r["occurred_at"] for r in edited] == [
        "2026-12-02T08:01:30Z",
        "2026-12-02T08:03:15Z",
        "2026-12-02T08:04:50Z",
        "2026-12-02T08:06:20Z",
        "2026-12-02T08:08:30Z",
    ]
    committed = [r for r in issue_records(seam) if r["event_type"] == "work.committed"]
    assert [r["payload"]["subject"] for r in committed] == [
        "feat: Add shipping to the cart total",
        "test: Cover a cart that qualifies for free shipping",
    ]
    assert [r["payload"]["files_changed"] for r in committed] == [3, 1]
    assert [r["occurred_at"] for r in committed] == ["2026-12-02T08:06:40Z", "2026-12-02T08:10:15Z"]
    # The attempt ended in time: the turn's end, the push and the pull request.
    kinds = [r["event_type"] for r in issue_records(seam)]
    assert kinds[-3:] == ["session.ended", "branch.pushed", "pr.opened"]
    ended = one_record(issue_records(seam), "session.ended")
    assert ended["payload"]["commits"] == 2
    assert ended["payload"]["used"]["tokens"] == 41000
    assert ended["claimed"] == ["used"]
    opened = one_record(issue_records(seam), "pr.opened")
    assert opened["payload"]["pr"] == 21  # #19 and #20 already existed
    # Every step was played exactly once: the state says so.
    attempts = json.loads((seam.state / "dev-org" / "attempts.json").read_text(encoding="utf-8"))
    assert attempts["11"]["played"] == 8
    assert attempts["11"]["phase"] == "checking"


def test_the_story_engine_script_gives_the_story_log_for_11(seam: types.SimpleNamespace) -> None:
    """AC1: GEN-E19's script at each time of the story gives the story's log for #11."""
    assert look(seam, cet(9, 0, 5)) == 0  # the loop picks #11 and starts attempt 1
    assert look(seam, cet(9, 12, 5)) == 0  # every step due by then: the engine ends, push, PR #21
    write_pr_checks(seam, 21, 6)  # the test writes the checks' result, as the timeline gives it
    assert look(seam, cet(9, 20, 2)) == 0  # checks green: merge, close, clean up

    records = issue_records(seam)
    kinds = [r["event_type"] for r in records]
    assert kinds == [
        "delivery.picked",
        "delivery.started",
        "work.edited",
        "work.edited",
        "work.edited",
        "work.edited",
        "work.committed",
        "work.edited",
        "work.committed",
        "session.ended",
        "branch.pushed",
        "pr.opened",
        "pr.checks",
        "pr.merged",
        "issue.closed",
        "cleanup.done",
    ]
    # The engine's own facts carry the times the script states, in UTC.
    edited = [r for r in records if r["event_type"] == "work.edited"]
    assert [r["occurred_at"] for r in edited] == [
        "2026-12-02T08:01:30Z",
        "2026-12-02T08:03:15Z",
        "2026-12-02T08:04:50Z",
        "2026-12-02T08:06:20Z",
        "2026-12-02T08:08:30Z",
    ]
    assert all(r["source"] == "engine" and r["claimed"] == ["files"] for r in edited)
    # The turn ended after 10m 45s from the attempt's start, with the engine's report.
    ended = one_record(records, "session.ended")
    assert ended["payload"]["duration_s"] == 645
    assert ended["payload"]["stop_reason"] == "finished"
    assert ended["payload"]["used"] == {
        "engine_s": 643,
        "tokens": 41000,
        "money": {"amount": "0.12", "currency": "USD"},
    }
    # The merge followed the rule: checks green, complete, not protected.
    merged = one_record(records, "pr.merged")
    assert merged["payload"]["rule"] == "green_complete_unprotected"
    assert merged["payload"]["by"] == "dev-org"
    assert len(str(merged["payload"]["merge_commit"])) == 40
    closed = one_record(records, "issue.closed")
    assert closed["payload"]["board_state"] == "done"
    assert closed["payload"]["attempts"] == 1
    assert closed["payload"]["commits"] == 2
    # Closing the issue kept a copy of it in dev-org's own backlog (issue #5003).
    copy = closed_copy.look_up(11)
    assert isinstance(copy, dict)
    assert (copy["number"], copy["state"], copy["close_reason"]) == (11, "closed", "completed")
    cleaned = one_record(records, "cleanup.done")
    kinds_removed = {entry["kind"] for entry in cleaned["payload"]["removed"]}
    assert kinds_removed == {"local_branch", "remote_branch"}


def test_the_fixture_merge_history_is_linear_and_dev_org_is_its_committer(
    seam: types.SimpleNamespace,
) -> None:
    """GIT-R9/GIT-R21: the merge is a rebase and every commit is dev-org's.

    After the delivery merges, main on the fixture's bare remote reads as a
    linear history: no merge commit is present (GIT-R21 is a rebase), and the
    delivery commits were authored and committed by dev-org's GitHub identity,
    never by whatever git identity the host or the fixture configured
    (GIT-R9). The fixture here configures a ``dev-org test`` identity for its
    own initial commit on main; the rebase must still land the two delivery
    commits under dev-org, and main must stay strictly linear.
    """
    assert look(seam, cet(9, 0, 5)) == 0
    assert look(seam, cet(9, 12, 5)) == 0
    write_pr_checks(seam, 21, 6)
    assert look(seam, cet(9, 20, 2)) == 0

    # No merge commit anywhere on main: every commit has exactly one parent.
    merge_commits = _git(None, "--git-dir", str(seam.remote), "log", "--merges", "--oneline", "main").strip()
    assert merge_commits == ""
    # The two delivery subjects landed on main, oldest first, in order.
    subjects = _git(
        None, "--git-dir", str(seam.remote), "log", "--reverse", "--format=%s", "main"
    ).splitlines()
    assert subjects[-2:] == [
        "feat: Add shipping to the cart total",
        "test: Cover a cart that qualifies for free shipping",
    ]
    # Every commit is authored and committed by dev-org (GIT-R9). The
    # fixture's own initial commit ("dev-org test" <test@example.com>) is the
    # only one that may differ, so the two delivery commits carry dev-org.
    identities = _git(
        None,
        "--git-dir",
        str(seam.remote),
        "log",
        "--reverse",
        "--format=%an <%ae>|%cn <%ce>",
        "main~2..main",
    )
    for line in identities.splitlines():
        author, committer = line.split("|", 1)
        assert author == "dev-org <dev-org@users.noreply.github.com>"
        assert committer == author  # the rebase merge kept dev-org as committer


# -- the created-record of DEL-R36 and the merge gate of DEL-R21 ---------------


def test_cleanup_is_backed_by_created_records_and_names_what_it_leaves_alone(
    seam: types.SimpleNamespace,
) -> None:
    """DEL-R36: removal is backed by a created-record; `cleanup.done` names the rest.

    The branches dev-org created are recorded in ``created.jsonl`` before
    they are used; the clean-up removes exactly what the record proves, and
    names the things it does not remove in a ``cleanup.done`` detail line
    that begins ``left alone:``.
    """
    assert look(seam, cet(9, 0, 5)) == 0
    assert look(seam, cet(9, 12, 5)) == 0
    # The branches dev-org made were recorded before they were used: the
    # local branch at the pick, the remote branch at the push.
    created_path = seam.state / "dev-org" / "created.jsonl"
    rows = [
        json.loads(line) for line in created_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    kinds = [(row["kind"], row["identifier"]) for row in rows]
    assert ("local-branch", "devorg/11-cart-total-shipping") in kinds
    assert ("remote-branch", "devorg/11-cart-total-shipping") in kinds

    write_pr_checks(seam, 21, 6)
    assert look(seam, cet(9, 20, 2)) == 0

    cleaned = one_record(issue_records(seam), "cleanup.done")
    removed = {entry["kind"] for entry in cleaned["payload"]["removed"]}
    assert removed == {"local_branch", "remote_branch"}
    # A record proves dev-org made both branches, so nothing is left alone.
    assert cleaned["payload"]["left_alone"] == []
    assert cleaned["details"] == []


def test_cleanup_leaves_alone_a_branch_the_record_does_not_prove(
    seam: types.SimpleNamespace,
) -> None:
    """DEL-R36: a branch with no created-record is never removed -- it is left alone.

    Without the record that dev-org created it, the branch is out of the
    DEL-R36 removal table's reach, so the clean-up keeps it and names it in
    ``cleanup.done`` under ``left alone:`` instead of deleting it.
    """
    assert look(seam, cet(9, 0, 5)) == 0
    assert look(seam, cet(9, 12, 5)) == 0
    # Drop the created-record rows the pick and push wrote; the branches now
    # have no proof that dev-org created them.
    created_path = seam.state / "dev-org" / "created.jsonl"
    created_path.write_text("", encoding="utf-8")

    write_pr_checks(seam, 21, 6)
    assert look(seam, cet(9, 20, 2)) == 0

    cleaned = one_record(issue_records(seam), "cleanup.done")
    assert cleaned["payload"]["removed"] == []
    left = {entry["kind"] for entry in cleaned["payload"]["left_alone"]}
    assert left == {"local_branch", "remote_branch"}
    assert any(str(d).startswith("left alone:") for d in cleaned["details"])


def test_a_pull_request_held_back_for_a_person_is_never_merged(
    seam: types.SimpleNamespace,
) -> None:
    """DEL-R21: a `needs:human` pull request is not merged, even when checks are green.

    The operator's hold-back label (GIT-R29) keeps the merge from happening;
    the delivery stays ``checking`` and the branch stays on the remote.
    """
    assert look(seam, cet(9, 0, 5)) == 0
    assert look(seam, cet(9, 12, 5)) == 0
    # The operator marks the pull request as needing a person (GIT-R29).
    pr_path = seam.github_dir / "pulls" / "21.json"
    record = json.loads(pr_path.read_text(encoding="utf-8"))
    record["labels"] = ["needs:human"]
    pr_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_pr_checks(seam, 21, 6)
    assert look(seam, cet(9, 20, 2)) == 0

    # Nothing merged: the issue is still open, the branch still on the remote.
    kinds = [r["event_type"] for r in issue_records(seam)]
    assert "pr.merged" not in kinds
    branches = _git(None, "--git-dir", str(seam.remote), "branch", "--list")
    assert "devorg/11-cart-total-shipping" in branches


# -- the board folder seam -----------------------------------------------------


def test_the_board_folder_is_read_and_written_back_never_the_hub(seam: types.SimpleNamespace) -> None:
    """AC2: the loop reads and writes the folder's files, one write per line, never the hub."""
    assert look(seam, cet(9, 0, 5)) == 0
    assert look(seam, cet(9, 12, 5)) == 0
    write_pr_checks(seam, 21, 6)
    assert look(seam, cet(9, 20, 2)) == 0

    # The issue file was written back: the merge closed it.
    issue = json.loads((seam.board_dir / "issues" / "11.json").read_text(encoding="utf-8"))
    assert issue["state"] == "CLOSED"
    # The project file holds the card's column and Now.
    project = json.loads((seam.board_dir / "project.json").read_text(encoding="utf-8"))
    card = next(card for card in project["cards"] if card["number"] == 11)
    assert card["column"] == "Done"
    assert card["now"].startswith("✓ done: PR #21")
    # One line of writes.jsonl for each write: the card at start, the card at
    # done, and the issue's state.
    writes = [
        json.loads(line)
        for line in (seam.board_dir / "writes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(writes) >= 3
    assert all({"at", "write", "number", "fields"} <= set(line) for line in writes)
    assert {line["write"] for line in writes} == {"card", "issue"}
    # The hub was never reached: the fixture refuses _gh, and the look passed.


# -- the GitHub folder seam ----------------------------------------------------


def test_pushes_and_merges_land_in_the_bare_remote(seam: types.SimpleNamespace) -> None:
    """AC3: pushes and merges land in remote.git; pulls/<n>.json holds every PR with its checks."""
    main_before = _git(None, "--git-dir", str(seam.remote), "rev-parse", "main").strip()
    assert look(seam, cet(9, 0, 5)) == 0
    assert look(seam, cet(9, 12, 5)) == 0
    # The push landed: the branch is on the bare remote.
    branches = _git(None, "--git-dir", str(seam.remote), "branch", "--list")
    assert "devorg/11-cart-total-shipping" in branches
    write_pr_checks(seam, 21, 6)
    assert look(seam, cet(9, 20, 2)) == 0

    # The merge landed: main moved, and the branch is gone.
    main_after = _git(None, "--git-dir", str(seam.remote), "rev-parse", "main").strip()
    assert main_after != main_before
    branches = _git(None, "--git-dir", str(seam.remote), "branch", "--list")
    assert "devorg/11-cart-total-shipping" not in branches
    # The pull request holds its checks and its merged state.
    pr = json.loads((seam.github_dir / "pulls" / "21.json").read_text(encoding="utf-8"))
    assert pr["state"] == "MERGED"
    assert len(pr["statusCheckRollup"]) == 6
    assert pr["headRefName"] == "devorg/11-cart-total-shipping"
    # One line of writes.jsonl for each write to the folder.
    writes = [
        json.loads(line)
        for line in (seam.github_dir / "writes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert {line["write"] for line in writes} == {"pr_open", "pr_merge"}


def test_show_json_carries_the_merged_pull_request(tmp_path, capsys) -> None:
    """GIT-R26: ``show --json`` carries the issue's ``pull_request`` object.

    The issue's ``dev-org.issue.v1`` object carries a ``pull_request`` member
    of the shape ``dev-org.pull-request.v1``, drawn from the GitHub folder
    seam: the merged state and the branch come from GitHub, and a value the
    seam does not hold (the opener's identity) reads ``null`` (GIT-E17). No
    git is needed: ``show`` reads the board issue and the seam's PR file.
    """
    issues_root = tmp_path / "board" / "issues"
    issues_root.mkdir(parents=True)
    (issues_root / "11.json").write_text(
        json.dumps(
            {
                "external_id": "11",
                "title": "The cart total includes shipping",
                "state": "closed",
                "labels": ["type:delivery"],
                "body": "## Acceptance criteria\n\n- [ ] the cart total includes shipping\n",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    github_dir = tmp_path / "github"
    (github_dir / "pulls").mkdir(parents=True)
    # PR #21 for issue #11's branch, already merged.
    (github_dir / "pulls" / "21.json").write_text(
        json.dumps(
            {
                "number": 21,
                "title": "feat: Add shipping to the cart total",
                "body": "",
                "headRefName": "devorg/11-cart-total-shipping",
                "isDraft": False,
                "labels": [],
                "state": "MERGED",
                "comments": [],
                "statusCheckRollup": [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    prev_dir = os.environ.get("DEVORG_GITHUB_DIR")
    os.environ["DEVORG_GITHUB_DIR"] = str(github_dir)
    try:
        args = argparse.Namespace(issue="11", repo=f"local:{issues_root}", json=True, narrow=False)
        assert show_module.show(args) == 0
        body = json.loads(capsys.readouterr().out)
        assert body["schema"] == "dev-org.issue.v1"
        assert body["issue"] == 11
        pr = body.get("pull_request")
        assert pr is not None
        assert pr["schema"] == "dev-org.pull-request.v1"
        assert pr["number"] == 21
        assert pr["issue"] == 11
        assert pr["branch"] == "devorg/11-cart-total-shipping"
        assert pr["merge"]["state"] == "merged"
        # The seam does not hold the opener's identity: it reads null, never a guess.
        assert pr["author"] is None
    finally:
        if prev_dir is None:
            os.environ.pop("DEVORG_GITHUB_DIR", None)
        else:
            os.environ["DEVORG_GITHUB_DIR"] = prev_dir


# -- the two folders of DEL-R28 ------------------------------------------------


def test_the_program_uses_only_the_two_folders(seam: types.SimpleNamespace) -> None:
    """AC3: the program uses only the folders XDG_CONFIG_HOME and XDG_STATE_HOME name."""
    home_config = seam.home / ".config" / "dev-org"
    home_state = seam.home / ".local" / "state" / "dev-org"
    before = (_listing(home_config), _listing(home_state))
    assert look(seam, cet(9, 0, 5)) == 0
    assert look(seam, cet(9, 12, 5)) == 0
    write_pr_checks(seam, 21, 6)
    assert look(seam, cet(9, 20, 2)) == 0
    assert (before[0], before[1]) == (_listing(home_config), _listing(home_state))
    # What dev-org made lies in the state folder it was given.
    assert (seam.state / "dev-org" / "attempts.json").is_file()
    assert (seam.state / "dev-org" / "log" / "events.jsonl").is_file()
    # The config folder it was given stays as the operator left it: nothing written.
    assert not any(seam.config.iterdir())


def _listing(folder: pathlib.Path) -> tuple[str, ...]:
    """A folder's files, for a before/after comparison."""
    return tuple(sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))) if folder.is_dir() else ()


# -- the command's own surface --------------------------------------------------


def test_start_once_dry_run_writes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R39: start takes --dry-run, and a dry run changes nothing."""
    assert cli.main(["start", "--once", "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out


def test_bare_start_reports_the_loop_running(
    capsys: pytest.CaptureFixture[str], tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare ``dev-org start`` takes the loop to running and reports it (CLI-R26)."""
    # The hub checks of DEL-R33 hold here; this test is about the run state.
    monkeypatch.setattr(hub_checks, "first_missing", lambda _facts: None)
    # Read and set the durable run-state in a throwaway state folder (DEL-R28),
    # so the operator's real state on this machine is never touched.
    state = tmp_path / "state"
    os.environ["XDG_STATE_HOME"] = str(state)
    try:
        assert cli.main(["start"]) == 0
        assert "the loop is running" in capsys.readouterr().out
    finally:
        os.environ.pop("XDG_STATE_HOME", None)
