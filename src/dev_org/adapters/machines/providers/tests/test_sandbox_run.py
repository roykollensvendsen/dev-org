"""One command runs a job in a rented room and brings the result home.

Issue #369's criteria, all against the in-memory ``FakeSandbox``:

1. One call makes exactly one room, runs the command, returns its exit code,
   output and the result file's hash, and ends the room also when the
   command fails, times out, or the work in the room breaks.
2. Without the paid-run go, without a cap, or with the day's cap reached, no
   room is made and the command says why; nothing runs locally instead.
3. No argument list, file or room description sent to the room holds a
   secret from the hub's environment.
4. Results are untrusted and kept apart from the working tree.

The spending guard is the real ``SpendGuard`` of issue #345. Its journal
here is a stand-in that keeps the day's reservations in memory with the
same answers as the PostgreSQL one, so these tests need no database; the
locking under two processes is #345's to prove.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import shlex
import subprocess
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import complexity, noqa_count
from dev_org.adapters.machines.providers import jobs as jobs_module
from dev_org.adapters.machines.providers.job_request import JobRequest
from dev_org.adapters.machines.providers.jobs import (
    KEY_PREFIX,
    ROOM_BUNDLE,
    ROOM_CHECKOUT,
    JobResult,
    new_key,
    run_job,
)
from dev_org.adapters.machines.providers.sandbox_io import (
    ExecResult,
    FakeSandbox,
    SandboxError,
    SandboxSpec,
    UnsupportedOperation,
)
from dev_org.adapters.machines.providers.spend import CAP_SETTING, GO_SWITCH, SpendGuard, SpendRefused
from dev_org.entries.commands import sandbox as sandbox_cmd
from dev_org.foundation.state.operation_journal import PostgresOperationJournal
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import sandbox_job

if TYPE_CHECKING:
    from collections.abc import Sequence

GO = {GO_SWITCH: "on", CAP_SETTING: "1.00"}
RATE = Decimal("0.60")  # USD per hour: a 2400 s room reserves 0.40 USD
REPORT = b'<testsuite tests="3" failures="0"/>'
COST = Decimal("0.0021")


class _Connection:
    """A database connection that only remembers whether it was closed."""

    closed = False

    def close(self) -> None:
        self.closed = True


class _Store:
    def __init__(self) -> None:
        self.conn = _Connection()


class _Journal(PostgresOperationJournal):
    """The day's spend rows in memory, answering as the PostgreSQL journal does."""

    def __init__(self) -> None:  # no database: the store only holds a stand-in connection
        self.rows: dict[str, dict[str, object]] = {}
        self.store = _Store()  # type: ignore[assignment]

    def reserve_within_cap(
        self, operation: dict[str, object], *, cap: Decimal
    ) -> tuple[dict[str, object] | None, Decimal]:
        key = str(operation["operation_key"])
        same_day = [
            r
            for r in self.rows.values()
            if r["operation"] == operation["operation"] and r["day"] == operation["day"]
        ]
        total = sum((Decimal(str(r["charge_usd"])) for r in same_day), Decimal(0))
        if key in self.rows:
            return self.rows[key], total
        if total + Decimal(str(operation["charge_usd"])) > cap:
            return None, total
        self.rows[key] = dict(operation)
        return self.rows[key], total

    def record(self, operation: object) -> None:
        assert isinstance(operation, dict)
        self.rows[str(operation["operation_key"])] = dict(operation)


class _Sandbox(FakeSandbox):
    """The stand-in, also keeping every spec it was asked to create."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.specs: list[SandboxSpec] = []

    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        self.specs.append(spec)
        return super().create(spec=spec, idempotency_key=idempotency_key)


def _room_runs(files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
    """The room's side of a job: clone the bundle, run the suite, write a report."""
    del stdin
    if list(argv[:2]) == ["git", "clone"]:
        ok = ROOM_BUNDLE in files
        return ExecResult(exit_code=0 if ok else 128, timed_out=False, output_tail="" if ok else "no bundle")
    if list(argv[:1]) == ["pytest"]:
        files[f"{ROOM_CHECKOUT}/report.xml"] = REPORT
        return ExecResult(exit_code=0, timed_out=False, output_tail="3 passed in 0.10s")
    return ExecResult(exit_code=127, timed_out=False, output_tail=f"{argv[0]}: command not found")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A small git repository with one commit."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text("a repository\n")
    for argv in (
        ["git", "init", "--quiet"],
        ["git", "add", "README.md"],
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--quiet", "-m", "one"],
    ):
        subprocess.run(argv, cwd=root, check=True, capture_output=True)
    return root


def _head(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _run(  # noqa: PLR0913 - the knobs one job has
    repo: Path,
    out: Path,
    *,
    sandbox: FakeSandbox,
    journal: _Journal,
    environ: dict[str, str],
    argv: Sequence[str] = ("pytest",),
    timeout_s: int = 60,
    nonce: str = "t1",
) -> JobResult:
    commit = _head(repo)
    request = JobRequest(
        backend="fake",
        rate_usd_per_hour=RATE,
        repo=repo,
        commit=commit,
        argv=list(argv),
        results=["report.xml"],
        results_dir=out,
        key=new_key(commit, nonce),
        image="debian-13",
        size="2cpu-4gib",
        lifetime_s=2400,
        timeout_s=timeout_s,
    )
    return run_job(request, sandbox=sandbox, guard=SpendGuard(journal, environ=environ))


def _spend_rows(journal: _Journal) -> list[dict[str, object]]:
    return [r for r in journal.rows.values() if r["operation"] == "spend"]


# -- 1. one call, one room, ended whatever happens ---------------------------


def test_one_call_makes_one_room_runs_the_job_and_brings_the_report_home(repo: Path, tmp_path: Path) -> None:
    fake, journal = _Sandbox(run=_room_runs, cost_usd=COST), _Journal()
    out = tmp_path / "results"

    done = _run(repo, out, sandbox=fake, journal=journal, environ=GO)

    assert len(fake.specs) == 1
    assert (done.stage, done.exit_code, done.timed_out) == ("run", 0, False)
    assert done.output_tail == "3 passed in 0.10s"
    assert done.results == {"report.xml": hashlib.sha256(REPORT).hexdigest()}
    assert (out / "report.xml").read_bytes() == REPORT
    assert done.cost_usd == COST
    assert fake.live(prefix=KEY_PREFIX) == []
    spec = fake.specs[0]
    assert (spec.network, spec.lifetime_s, spec.cap_usd) == ("deny_all", 2400, Decimal("0.40"))
    assert ("dev-org", "sandbox-run") in spec.labels
    (row,) = _spend_rows(journal)
    assert (row["status"], row["cost_usd"]) == ("settled", str(COST))


def test_the_bundle_in_the_room_is_the_repository_at_the_commit(repo: Path, tmp_path: Path) -> None:
    fake = _Sandbox(run=_room_runs, cost_usd=COST)
    _run(repo, tmp_path / "results", sandbox=fake, journal=_Journal(), environ=GO)

    bundle = tmp_path / "back.bundle"
    bundle.write_bytes(fake.files("fake-1")[ROOM_BUNDLE])
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "--quiet", "--branch", "job", str(bundle), str(clone)], check=True)
    assert _head(clone) == _head(repo)
    assert (clone / "README.md").read_text() == "a repository\n"


@pytest.mark.parametrize(
    ("argv", "exit_code", "timed_out"),
    [(("false",), 1, False), (("sleep", "120"), 124, True)],
    ids=["fails", "times-out"],
)
def test_the_room_is_ended_when_the_command_fails_or_times_out(
    repo: Path,
    tmp_path: Path,
    argv: tuple[str, ...],
    exit_code: int,
    timed_out: bool,  # noqa: FBT001
) -> None:
    fake, journal = _Sandbox(run=_room_runs, cost_usd=COST), _Journal()

    done = _run(
        repo, tmp_path / "results", sandbox=fake, journal=journal, environ=GO, argv=argv, timeout_s=60
    )

    assert (done.exit_code, done.timed_out) == (exit_code, timed_out)
    assert done.missing == ("report.xml",)
    assert len(fake.specs) == 1
    assert fake.live(prefix=KEY_PREFIX) == []
    assert [r["status"] for r in _spend_rows(journal)] == ["settled"]


def test_the_room_is_ended_and_the_cost_settled_when_the_work_in_it_breaks(
    repo: Path, tmp_path: Path
) -> None:
    fake, journal = _Sandbox(run=_room_runs, without=["get"]), _Journal()

    with pytest.raises(UnsupportedOperation):
        _run(repo, tmp_path / "results", sandbox=fake, journal=journal, environ=GO)

    assert fake.live(prefix=KEY_PREFIX) == []
    (row,) = _spend_rows(journal)
    assert (row["status"], row["cost_usd"], row["charge_usd"]) == ("unknown", None, "0.40")


# -- 2. no go, no cap, cap reached: no room, and never a local run -----------


@pytest.mark.parametrize(
    ("environ", "says"),
    [({CAP_SETTING: "1.00"}, GO_SWITCH), ({GO_SWITCH: "on"}, CAP_SETTING)],
    ids=["no-go", "no-cap"],
)
def test_no_room_is_made_without_the_go_or_without_a_cap(
    repo: Path, tmp_path: Path, environ: dict[str, str], says: str
) -> None:
    fake, journal = _Sandbox(run=_room_runs), _Journal()

    with pytest.raises(SpendRefused, match=says):
        _run(repo, tmp_path / "results", sandbox=fake, journal=journal, environ=environ)

    assert fake.specs == []
    assert journal.rows == {}


def test_no_room_is_made_once_the_day_s_cap_is_reached(repo: Path, tmp_path: Path) -> None:
    fake, journal = _Sandbox(run=_room_runs), _Journal()
    # The stand-in cannot say what a room cost, so each run keeps its whole
    # 0.40 reservation counting: two fit under 1.00, a third would not.
    _run(repo, tmp_path / "a", sandbox=fake, journal=journal, environ=GO, nonce="a")
    _run(repo, tmp_path / "b", sandbox=fake, journal=journal, environ=GO, nonce="b")

    with pytest.raises(SpendRefused, match="already reserved"):
        _run(repo, tmp_path / "c", sandbox=fake, journal=journal, environ=GO, nonce="c")

    assert len(fake.specs) == 2
    assert fake.live(prefix=KEY_PREFIX) == []


# -- the command itself ------------------------------------------------------


def _args(**given: str | None) -> argparse.Namespace:
    values: dict[str, str | None] = {
        "action": "run",
        "provider": "fake",
        "commit": None,
        "job_command": "pytest",
        "result": "report.xml",
        "out": None,
        "lifetime": None,
        "timeout": None,
    }
    values.update(given)
    return argparse.Namespace(**values)


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, repo: Path) -> tuple[_Sandbox, _Journal]:
    """The command pointed at the stand-in room and the in-memory spend journal."""
    fake, journal = _Sandbox(run=_room_runs, cost_usd=COST), _Journal()
    monkeypatch.setattr(
        sandbox_cmd,
        "PROVIDERS",
        {"fake": sandbox_cmd.SandboxBackend(open=lambda: fake, rate_usd_per_hour=RATE, image="i", size="s")},
    )
    monkeypatch.setattr(delivery_wiring, "_durable_operation_journal", lambda: journal)
    monkeypatch.chdir(repo)
    for name in (GO_SWITCH, CAP_SETTING):
        monkeypatch.delenv(name, raising=False)
    return fake, journal


LOCAL_MARK = "ran-locally"


@pytest.mark.parametrize(
    ("environ", "provider", "says"),
    [
        ({CAP_SETTING: "1.00"}, "fake", f"stays off until {GO_SWITCH}=on"),
        ({GO_SWITCH: "on"}, "fake", f"daily cap in dollars in {CAP_SETTING}"),
        ({GO_SWITCH: "on", CAP_SETTING: "0.50"}, "fake", "already reserved"),
        ({**GO}, "cathedral", "no adapter for provider 'cathedral'"),
    ],
    ids=["no-go", "no-cap", "cap-reached", "no-adapter"],
)
def test_the_command_says_why_it_made_no_room_and_never_runs_locally(  # noqa: PLR0913, PLR0917
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    environ: dict[str, str],
    provider: str,
    says: str,
) -> None:
    fake, journal = wired
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    if says == "already reserved":
        journal.rows["spend-earlier"] = {
            "operation_key": "spend-earlier",
            "operation": "spend",
            "day": _today(),
            "charge_usd": "0.30",
        }

    code = sandbox_cmd.sandbox(_args(provider=provider, job_command=f"touch {LOCAL_MARK}"))

    printed = capsys.readouterr().out
    assert code == 1
    assert says in printed
    assert "nothing runs locally instead" in printed
    assert fake.specs == []
    assert not (repo / LOCAL_MARK).exists()


def _today() -> str:
    """Today as the spending guard counts days, in UTC."""
    return datetime.now(UTC).date().isoformat()


def test_the_command_prints_the_exit_code_the_report_hash_and_the_cost(
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    fake, _ = wired
    for name, value in GO.items():
        monkeypatch.setenv(name, value)

    code = sandbox_cmd.sandbox(_args(out=str(tmp_path / "out")))

    printed = capsys.readouterr().out
    assert code == 0
    assert len(fake.specs) == 1
    assert "exit code: 0" in printed
    assert f"sha256={hashlib.sha256(REPORT).hexdigest()}" in printed
    assert f"cost: {COST} USD (reserved up to 0.40 USD)" in printed
    assert fake.live(prefix=KEY_PREFIX) == []


# -- 3. no secret reaches the room ------------------------------------------


def test_no_secret_from_the_hub_reaches_the_room(
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake, _ = wired
    token = "ghp_PLANTEDfakeTOKEN0000000000000000000000"  # noqa: S105 - a planted fake, not a secret
    for name in ("GITHUB_TOKEN", "ANTHROPIC_API_KEY", "DEVORG_PG_DSN", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(name, f"{name}={token}")
    for name, value in GO.items():
        monkeypatch.setenv(name, value)

    assert sandbox_cmd.sandbox(_args(out=str(tmp_path / "out"))) == 0

    (spec,) = fake.specs
    sent: list[bytes] = [repr(spec).encode()]
    sent += [" ".join(argv).encode() + cwd.encode() for argv, cwd in fake.commands("fake-1")]
    sent += list(fake.files("fake-1").values())
    assert all(token.encode() not in blob for blob in sent)
    assert all(b"GITHUB_TOKEN" not in blob and b"API_KEY" not in blob for blob in sent)


# -- 4. results are untrusted and kept apart --------------------------------


def test_results_may_not_land_inside_the_working_tree(repo: Path) -> None:
    fake = _Sandbox(run=_room_runs)

    with pytest.raises(ValueError, match="kept apart from the working tree"):
        _run(repo, repo / "results", sandbox=fake, journal=_Journal(), environ=GO)

    assert fake.specs == []


@pytest.mark.parametrize("name", ["../escape.xml", "sub/report.xml", ".."])
def test_a_result_is_a_plain_file_name(repo: Path, tmp_path: Path, name: str) -> None:
    fake = _Sandbox(run=_room_runs)

    with pytest.raises(ValueError, match="plain file name"):
        run_job(
            JobRequest(
                backend="fake",
                rate_usd_per_hour=RATE,
                repo=repo,
                commit=_head(repo),
                argv=["pytest"],
                results=[name],
                results_dir=tmp_path / "out",
                key=new_key(_head(repo), "t1"),
                image="debian-13",
                size="2cpu-4gib",
                lifetime_s=2400,
                timeout_s=60,
            ),
            sandbox=fake,
            guard=SpendGuard(_Journal(), environ=GO),
        )

    assert fake.specs == []


@pytest.mark.parametrize("planted", ["file", "symlink-into-the-tree"])
def test_a_result_never_overwrites_or_follows_a_path_already_there(
    repo: Path, tmp_path: Path, planted: str
) -> None:
    fake = _Sandbox(run=_room_runs, cost_usd=COST)
    out = tmp_path / "results"
    out.mkdir()
    if planted == "file":
        (out / "report.xml").write_bytes(b"kept")
        target = out / "report.xml"
    else:
        target = repo / "README.md"
        (out / "report.xml").symlink_to(target)
    before = target.read_bytes()

    with pytest.raises(ValueError, match="already there"):
        _run(repo, out, sandbox=fake, journal=_Journal(), environ=GO)

    assert fake.specs == []
    assert target.read_bytes() == before


# -- a room is never left behind, and no error hides another ----------------


class _AnswerLost(_Sandbox):
    """The provider makes the room, but its answer never reaches the hub."""

    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        super().create(spec=spec, idempotency_key=idempotency_key)
        msg = "no answer from the provider within 30 s"
        raise SandboxError(msg)


def test_a_room_made_by_a_create_whose_answer_was_lost_is_found_and_ended(repo: Path, tmp_path: Path) -> None:
    fake, journal = _AnswerLost(run=_room_runs, cost_usd=COST), _Journal()

    with pytest.raises(SandboxError, match="no answer"):
        _run(repo, tmp_path / "results", sandbox=fake, journal=journal, environ=GO)

    assert len(fake.specs) == 1
    assert fake.live(prefix=KEY_PREFIX) == []
    (row,) = _spend_rows(journal)
    assert (row["status"], row["cost_usd"]) == ("settled", str(COST))


class _SettleFails(_Journal):
    """The journal goes away between the reservation and the settling."""

    def record(self, operation: object) -> None:
        del operation
        msg = "the database went away"
        raise RuntimeError(msg)


def test_a_failure_to_settle_does_not_hide_why_the_job_broke(repo: Path, tmp_path: Path) -> None:
    fake = _Sandbox(run=_room_runs, without=["get"])

    with pytest.raises(UnsupportedOperation) as broke:
        _run(repo, tmp_path / "results", sandbox=fake, journal=_SettleFails(), environ=GO)

    assert any("the database went away" in note for note in broke.value.__notes__)
    assert fake.live(prefix=KEY_PREFIX) == []


@pytest.mark.usefixtures("wired")
def test_the_command_reports_a_broken_run_plainly_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    broken = _Sandbox(run=_room_runs, without=["put"])
    monkeypatch.setattr(
        sandbox_cmd,
        "PROVIDERS",
        {
            "fake": sandbox_cmd.SandboxBackend(
                open=lambda: broken, rate_usd_per_hour=RATE, image="i", size="s"
            )
        },
    )
    for name, value in GO.items():
        monkeypatch.setenv(name, value)

    code = sandbox_cmd.sandbox(_args(out=str(tmp_path / "out")))

    printed = capsys.readouterr().out
    assert code == 1
    assert "fake cannot do put" in printed
    assert "nothing runs locally instead" in printed
    assert broken.live(prefix=KEY_PREFIX) == []


def test_a_refused_run_leaves_no_results_directory_and_closes_the_database(
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake, journal = wired
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    monkeypatch.setenv(GO_SWITCH, "on")
    monkeypatch.setenv(CAP_SETTING, "0.10")  # below the 0.40 one room reserves

    assert sandbox_cmd.sandbox(_args()) == 1

    assert fake.specs == []
    assert list(scratch.iterdir()) == []
    assert journal.store.conn.closed  # type: ignore[attr-defined]


def test_the_command_closes_the_database_after_a_run(
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _, journal = wired
    for name, value in GO.items():
        monkeypatch.setenv(name, value)

    assert sandbox_cmd.sandbox(_args(out=str(tmp_path / "out"))) == 0

    assert journal.store.conn.closed  # type: ignore[attr-defined]


def test_the_default_job_does_not_reach_for_the_network() -> None:
    # The room's network is closed, so the default test run must use what the
    # image already holds and fail at once, not wait on a download.
    assert "--offline" in shlex.split(sandbox_cmd.DEFAULT_COMMAND)


# -- what the command says, how it exits and what it assumes (issue #2683) ----

NOT_LOCAL = "no room was made and nothing runs locally instead."


@pytest.mark.parametrize(
    "case",
    [
        ({}, {}, f"a run on fake costs money and stays off until {GO_SWITCH}=on is set"),
        (
            {},
            {"provider": None},
            f"a run on a rented room costs money and stays off until {GO_SWITCH}=on is set",
        ),
        (GO, {"provider": None}, "name the provider with --provider <name>"),
        (GO, {"provider": "other"}, "no adapter for provider 'other' (adapters: fake)"),
        (
            {GO_SWITCH: "on"},
            {},
            f"a paid run needs a daily cap in dollars in {CAP_SETTING}; there is no default",
        ),
        (GO, {"lifetime": "soon"}, "invalid literal for int() with base 10: 'soon'"),
        (GO, {"timeout": "soon"}, "invalid literal for int() with base 10: 'soon'"),
        (GO, {"job_command": "echo 'open"}, "No closing quotation"),
        (GO, {"result": "a/b.xml"}, "a result is a plain file name in the checkout, not 'a/b.xml'"),
    ],
    ids=[
        "no-go",
        "no-go-no-provider",
        "no-provider",
        "no-adapter",
        "no-cap",
        "lifetime",
        "timeout",
        "command",
        "result",
    ],
)
def test_a_refused_spend_or_a_wrong_value_prints_one_line_and_exits_1(
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[dict[str, str], dict[str, str | None], str],
) -> None:
    environ, given, says = case
    for name, value in environ.items():
        monkeypatch.setenv(name, value)

    code = sandbox_cmd.sandbox(_args(**given))

    assert (code, capsys.readouterr().out) == (1, f"dev-org sandbox: {says}; {NOT_LOCAL}\n")
    assert wired[0].specs == []


def test_a_run_that_broke_prints_its_error_and_notes_and_exits_1(
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def breaks(_request: JobRequest, **_: object) -> JobResult:
        error = SandboxError("the room went away")
        error.add_note("the first note")
        error.add_note("the second note")
        raise error

    for name, value in GO.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sandbox_job, "run_job", breaks)

    code = sandbox_cmd.sandbox(_args())

    assert (code, capsys.readouterr().out) == (
        1,
        (
            "dev-org sandbox: the run broke: SandboxError: the room went away; a room that was made was "
            "told to end and its cost settled against the day's cap (an unknown cost keeps the "
            "whole reservation counting); nothing runs locally instead.\n"
            "  the first note\n"
            "  the second note\n"
        ),
    )
    assert wired[1].store.conn.closed


def test_the_defaults_used_when_no_option_is_given(
    wired: tuple[_Sandbox, _Journal],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    repo: Path,
) -> None:
    asked: list[tuple[JobRequest, dict[str, object]]] = []

    def records(request: JobRequest, **services: object) -> JobResult:
        asked.append((request, services))
        msg = "far enough"
        raise SandboxError(msg)

    monkeypatch.setenv(GO_SWITCH, "on")
    monkeypatch.setattr(sandbox_job, "run_job", records)

    assert sandbox_cmd.sandbox(_args(job_command=None, result=None)) == 1

    assert "far enough" in capsys.readouterr().out
    ((job, services),) = asked
    assert job.argv == ["uv", "run", "--offline", "pytest", "-q", "--junitxml=dev-org-results.xml"]
    assert job.results == ["dev-org-results.xml"]
    assert (job.lifetime_s, job.timeout_s) == (2400, 1800)
    assert (job.repo, job.commit, job.results_dir) == (repo, _head(repo), None)
    assert (services["sandbox"], job.backend, job.rate_usd_per_hour) == (wired[0], "fake", RATE)
    assert (job.image, job.size) == ("i", "s")


def test_no_function_of_the_command_is_over_complexity_ten() -> None:
    """Counted as the quality ratchet counts, which is stricter than ruff."""
    tree = ast.parse(Path(sandbox_cmd.__file__).read_text(encoding="utf-8"))
    counted = {
        node.name: complexity(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }

    assert "sandbox" in counted
    assert {name: found for name, found in counted.items() if found > 10} == {}


def _arguments(node: ast.FunctionDef) -> int:
    """How many arguments a function takes, keyword-only ones included."""
    spec = node.args
    return len(spec.posonlyargs) + len(spec.args) + len(spec.kwonlyargs)


def test_a_job_s_steps_take_at_most_three_arguments_and_switch_no_limit_off() -> None:
    """Issue #3312: one request record carries the job, so no argument limit is switched off."""
    providers = Path(jobs_module.__file__).parent
    tree = ast.parse(Path(jobs_module.__file__).read_text(encoding="utf-8"))
    taken = {node.name: _arguments(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    assert {name: taken[name] for name in ("run_job", "_in_room", "_result")} == {
        "run_job": 3,
        "_in_room": 2,
        "_result": 3,
    }
    counts = {
        path.name: noqa_count(path.read_text(encoding="utf-8"))
        for path in providers.rglob("*.py")
        if "tests" not in path.relative_to(providers).parts
    }
    assert {name: found for name, found in counts.items() if found} == {}
