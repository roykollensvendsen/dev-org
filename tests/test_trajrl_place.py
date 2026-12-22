"""``dev-org deliver <issue> --place trajrl``, against a fake ``trajrl`` program (issue #349)."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_limits import _wire_delivery_entry
from tests.test_sandbox_engine import _Board, _engine, _Git

from dev_org import cli, hub_facts, service, settings
from dev_org.agents import sandbox_room, trajrl_adapter
from dev_org.agents.sandbox_engine import RoomFiles
from dev_org.attempts import trajrl_place
from dev_org.commands import stop_issue
from dev_org.core.delivery import DeliveryError, DeliveryRunner, make_policy
from dev_org.gateway.service import GatewayService, OperationJournal
from dev_org.providers.sandbox_io import ExecResult, FakeSandbox
from dev_org.sinks import loop_journal
from dev_org.state import forms
from dev_org.state.models import Attempt, Task
from dev_org.state.operation_journal import PostgresOperationJournal

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

KEY = "sk-disposable-model-key"
DISK_WORDS = "the-disk-keys-own-words"
SETTINGS = {
    "usd_per_day": 2,
    "launch_policies": ["rev17-generic-large"],
}

FAKE = '''#!/usr/bin/env python3
"""Keep machines as folders; the room script is played by a clone, a commit and a bundle."""
import base64, json, os, pathlib, shutil, signal, subprocess, sys, time

here = pathlib.Path(__file__).parent
rooms = here / "rooms"
rooms.mkdir(exist_ok=True)
args = sys.argv[1:]
with (here / "calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\\n")
command, rest = args[0], [a for a in args[1:] if a != "--json"]
if rest and rest[0] == "-passphrase-file":
    rest = rest[2:]


def place(name):
    room, colon, path = name.partition(":")
    return rooms / room / path.removeprefix("/root/") if colon else pathlib.Path(name)


def git(*words):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *words], check=True)


if command == "sizes":
    named = here / "sizes.json"
    print(named.read_text() if named.exists() else '[{"name": "large", "per_hour": 0.04}]')
elif command == "billing":
    named = here / "billing.json"
    print(named.read_text() if named.exists() else '{"balance": 100, "burn_per_hour": 0}')
elif command == "status":
    print(json.dumps([{"name": room.name} for room in rooms.iterdir()]))
elif command == "new":
    (rooms / rest[0]).mkdir()
    if (here / "late").exists():
        sys.exit("the machine never answered")
elif command == "rm":
    if (here / "stuck").exists() or "--yes" not in rest:
        sys.exit("rm needs --yes")
    shutil.rmtree(rooms / rest[0])
elif command == "cp":
    shutil.copy(place(rest[0]), place(rest[1]))
elif command == "egress":
    print((here / "egress.json").read_text())
elif command == "exec" and (here / "said").exists():
    if any("tail -c" in word for word in rest):
        print(json.dumps({"stdout": base64.b64encode((here / "said").read_bytes()).decode()}))
        sys.exit(1)
elif command == "exec" and "room.sh" in rest:
    if (here / "stop").exists():
        os.kill(int((here / "stop").read_text()), signal.SIGTERM)
        time.sleep(1)
        sys.exit(3)
    if (here / "fail").exists():
        sys.exit(3)
    room = rooms / rest[0]
    shutil.copy(room / "model.key", here / "key-seen")
    shutil.copy(room / "mandate.md", here / "mandate-seen")
    git("clone", "--quiet", str(room / "in.bundle"), str(room / "work"))
    (room / "work" / "made.txt").write_text("made in the machine")
    git("-C", str(room / "work"), "add", "made.txt")
    git("-C", str(room / "work"), "commit", "--quiet", "-m", "feat: Made")
    git("-C", str(room / "work"), "bundle", "create", "--quiet", str(room / "out.bundle"), "HEAD")
    (room / "report.json").write_text("{}")
'''


class _SharedJournal(PostgresOperationJournal):
    """The durable journal's surface over a list, so no database is needed."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, object]] = {}
        self.spent = Decimal(0)

    def claim(self, operation: dict[str, object]) -> bool:
        return bool(operation)

    def release(self, operation_key: str) -> None:
        self.rows.pop(operation_key, None)

    def record(self, operation: object) -> None:
        assert isinstance(operation, dict)
        self.rows[str(operation["operation_key"])] = operation

    def recorded(self, operation: str) -> list[dict[str, object]]:
        today = datetime.now(UTC).date().isoformat()
        earlier: dict[str, object] = {"operation": "spend", "day": today, "charge_usd": str(self.spent)}
        return [row for row in (earlier, *self.rows.values()) if row["operation"] == operation]

    def reserve_within_cap(
        self, operation: dict[str, object], *, cap: Decimal
    ) -> tuple[dict[str, object] | None, Decimal]:
        if self.spent + Decimal(str(operation["charge_usd"])) > cap:
            return None, self.spent
        self.record(operation)
        return operation, self.spent


class _Rig:
    """The delivery command with its outside world replaced; the fake program is real."""

    def __init__(self, tmp_path: pathlib.Path) -> None:
        self.folder = tmp_path / "program"
        self.checkout = tmp_path / "checkout"
        self.journal = _SharedJournal()
        self.rows: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []
        self.local_engines: list[object] = []
        self.delivered: list[str] = []

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def calls(self) -> list[list[str]]:
        log = self.folder / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def rentals(self) -> list[list[str]]:
        return [call for call in self.calls() if call[0] == "new"]

    def machines(self) -> list[pathlib.Path]:
        return list((self.folder / "rooms").iterdir())

    def deliver(self) -> int:
        words = ["deliver", "349", "--engine", "opencode", "--place", "trajrl", "--repo", "owner/repo"]
        args = cli.build_parser().parse_args([*words, "--workspace", str(self.checkout)])
        return vars(service)["_run_delivery"](args, external_id="GH-349")


def _checkout(where: pathlib.Path) -> None:
    where.mkdir()
    for words in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "init"]):
        named = ["-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "-C", str(where), *named, *words], check=True)


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> _Rig:
    made = _Rig(tmp_path)
    _checkout(made.checkout)
    made.folder.mkdir()
    program = made.folder / "trajrl"
    program.write_text(FAKE)
    program.chmod(0o755)
    key = tmp_path / ".config" / "dev-org-sandbox" / "key"
    key.parent.mkdir(parents=True)
    key.write_text(KEY)
    key.chmod(0o600)

    class Runner(DeliveryRunner):
        """Asks the engine for its commit as the real runner does; publishes nothing."""

        def deliver(self, *, external_id: str, **_: object) -> dict[str, object]:
            task = Task(id=f"t-{external_id}", organization_id="o", project_id="p", title="t")
            attempt = Attempt(id="a-1", task_id=task.id)
            made.delivered.append(
                self.engine.deliver_issue(task, attempt, "the mandate", "60s", str(made.checkout))
            )
            return {"external_id": external_id, "pr": "1", "branch": "b"}

    _wire_delivery_entry(monkeypatch, tmp_path)

    def local_engine(**_: object) -> object:
        made.local_engines.append(object())
        return made.local_engines[-1]

    monkeypatch.setattr(service.engine_registry, "opencode_adapter", lambda: local_engine)
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / ".config" / "dev-org"))
    monkeypatch.setattr(service, "DeliveryRunner", Runner)
    monkeypatch.setattr(service, "GitHubAdapter", lambda **_: made)
    monkeypatch.setattr(service, "_durable_operation_journal", lambda: made.journal)
    monkeypatch.setattr(loop_journal, "journal_trace_record", made.rows.append)
    monkeypatch.setattr(trajrl_adapter, "POLL_S", 0.01)
    digest = hashlib.sha256(program.read_bytes()).hexdigest()
    monkeypatch.setattr(trajrl_place, "ACCEPTED_SHA256", digest)
    monkeypatch.setenv("DEVORG_PAID_RUNS", "on")
    phrase = tmp_path / "passphrase"
    phrase.write_text(DISK_WORDS)
    phrase.chmod(0o600)
    _settings(monkeypatch, {**SETTINGS, "program": str(program), "passphrase_file": str(phrase)})
    return made


def _settings(monkeypatch: pytest.MonkeyPatch, table: dict[str, object]) -> None:
    lines = ['[project]\nmodel = "engy/deepseek-v4-flash-0731"\n[trajrl]']
    lines += [f"{name} = {json.dumps(value)}" for name, value in table.items()]
    lines += ["sign_in_expires_at = 2999-01-01T00:00:00Z"]
    path = pathlib.Path.home() / "config.toml"
    path.write_text("\n".join(lines))
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", path)


def _add_setting(monkeypatch: pytest.MonkeyPatch, name: str, value: object) -> None:
    path = pathlib.Path.home() / "config.toml"
    path.write_text(f"{path.read_text()}\n{name} = {json.dumps(value)}")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", path)


def _name_sizes(rig: _Rig, listed: object) -> None:
    (rig.folder / "sizes.json").write_text(json.dumps(listed))


def test_deliver_runs_on_a_trajrl_machine_and_the_key_goes_only_by_file(rig: _Rig) -> None:
    assert rig.deliver() == 0
    assert (rig.checkout / "made.txt").read_text() == "made in the machine"
    assert len(rig.delivered) == 1
    assert (rig.folder / "key-seen").read_text() == KEY
    assert (rig.folder / "mandate-seen").read_text() == "the mandate"
    assert {"new", "cp", "exec", "rm"} <= {call[0] for call in rig.calls()}
    for secret in (KEY, DISK_WORDS):
        assert secret not in json.dumps(rig.calls())
        assert secret not in json.dumps(rig.rows, default=str)
        assert secret not in json.dumps(rig.comments)
    [made] = [call for call in rig.calls() if call[0] == "new"]
    assert made[2:4] == ["-passphrase-file", str(rig.folder.parent / "passphrase")]
    assert rig.local_engines == []


def _switch_off(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    del rig
    monkeypatch.delenv("DEVORG_PAID_RUNS")


def _no_cap(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, {"program": str(rig.folder / "trajrl"), "launch_policies": ["p"]})


def _cap_spent(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    del monkeypatch
    rig.journal.spent = Decimal(2)


@pytest.mark.parametrize(
    ("change", "words"),
    [(_switch_off, "DEVORG_PAID_RUNS=on"), (_no_cap, "usd_per_day"), (_cap_spent, "already reserved 2 USD")],
)
def test_a_run_without_go_cap_or_money_left_is_refused_and_runs_nowhere(
    rig: _Rig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[_Rig, pytest.MonkeyPatch], None],
    words: str,
) -> None:
    change(rig, monkeypatch)
    assert rig.deliver() == 1
    said = capsys.readouterr().out
    assert words in said
    assert "nothing runs locally instead" in said
    assert (rig.rentals(), rig.local_engines, rig.delivered) == ([], [], [])


def test_the_reservation_uses_the_price_trajrl_names(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The small machine named at 0.04 USD an hour is held at 0.04, before it is rented."""
    _add_setting(monkeypatch, "size", "small")
    _name_sizes(rig, [{"name": "small", "per_hour": 0.04}, {"name": "large", "per_hour": 0.16}])
    lifetimes: list[int] = []
    reserve = trajrl_place.SpendGuard.reserve

    def seen(guard: trajrl_place.SpendGuard, **asked: Any) -> trajrl_place.Reservation:
        assert rig.rentals() == []
        lifetimes.append(asked["lifetime_s"])
        return reserve(guard, **asked)

    monkeypatch.setattr(trajrl_place.SpendGuard, "reserve", seen)
    assert rig.deliver() == 0
    [held] = [row for row in rig.journal.rows.values() if row.get("operation") == "spend"]
    assert Decimal(str(held["charge_usd"])) == Decimal("0.04") * lifetimes[0] / 3600
    [made] = rig.rentals()
    assert "-size=small" in made


@pytest.mark.parametrize(
    "listed",
    [
        [],
        [{"name": "small", "per_hour": 0.04}],
        [{"name": "large"}],
        [{"name": "large", "per_hour": 0}],
        {"error": "signed out"},
    ],
)
def test_a_machine_trajrl_names_no_price_for_is_refused_and_not_rented(
    rig: _Rig, capsys: pytest.CaptureFixture[str], listed: object
) -> None:
    _name_sizes(rig, listed)
    assert rig.deliver() == 1
    said = capsys.readouterr().out
    assert "TrajRL names no hourly price for a large machine" in said
    assert "nothing runs locally instead" in said
    assert (rig.rentals(), rig.local_engines, rig.delivered) == ([], [], [])
    assert [row for row in rig.journal.rows.values() if row.get("operation") == "spend"] == []


def _name_balance(rig: _Rig, balance: float, burn: float = 0) -> None:
    (rig.folder / "billing.json").write_text(json.dumps({"balance": balance, "burn_per_hour": burn}))


def _dry_run(monkeypatch: pytest.MonkeyPatch, *words: str) -> int:
    """The command as a person types it, on a clear issue and a hub that holds everything."""
    monkeypatch.setattr(stop_issue, "guard_deliverable", lambda *_, **__: None)
    monkeypatch.setattr(hub_facts, "refused_attempt", lambda *_, **__: None)
    return cli.main(["deliver", "349", "--dry-run", "--place", "trajrl", "--repo", "owner/repo", *words])


def _states(said: str) -> dict[str, str]:
    """Each check a dry run listed, to what it came to."""
    listed = [line.split("  ", 1) for line in said.splitlines() if not line.startswith("dev-org")]
    return {row[1].strip().partition(":")[0]: row[0].strip() for row in listed if len(row) > 1}


def _nothing_happened(rig: _Rig) -> bool:
    asked = {call[0] for call in rig.calls()} <= {"sizes", "billing"}
    return asked and not (rig.journal.rows or rig.rows or rig.comments or rig.local_engines or rig.delivered)


def test_a_dry_run_lists_every_check_made_before_renting(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _dry_run(monkeypatch) == 0
    said = capsys.readouterr().out
    assert _states(said) == dict.fromkeys(
        [
            "engine key",
            "place",
            "engine",
            "paid runs switch",
            "daily cap",
            "machine size",
            "model address",
            "model key file",
            "passphrase file",
            "pinned program",
            "sign-in date",
            "launch policies",
            "attempt time",
            "hourly price",
            "balance",
            "spending journal",
            "money left today",
        ],
        "ok",
    )
    assert "dev-org deliver: would deliver GH-349 on owner/repo" in said
    assert KEY not in said
    assert DISK_WORDS not in said
    assert _nothing_happened(rig)


def _no_journal(rig: _Rig, _: pytest.MonkeyPatch) -> str:
    vars(rig)["journal"] = OperationJournal()
    return "spending journal"


def _low_balance(rig: _Rig, _: pytest.MonkeyPatch) -> str:
    _name_balance(rig, 6.71)
    return "balance"


def _other_machine_running(rig: _Rig, _: pytest.MonkeyPatch) -> str:
    _name_balance(rig, 6.72, burn=0.01)
    return "balance"


def _balance_untold(rig: _Rig, _: pytest.MonkeyPatch) -> str:
    (rig.folder / "billing.json").write_text("signed out")
    return "balance"


def _no_passphrase(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> str:
    _settings(monkeypatch, {**SETTINGS, "program": str(rig.folder / "trajrl")})
    return "passphrase file"


def _other_program(_: _Rig, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(trajrl_place, "ACCEPTED_SHA256", "f" * 64)
    return "pinned program"


def _nothing_left(rig: _Rig, _: pytest.MonkeyPatch) -> str:
    rig.journal.spent = Decimal(2)
    return "money left today"


@pytest.mark.parametrize(
    "change",
    [
        _no_journal,
        _low_balance,
        _other_machine_running,
        _balance_untold,
        _no_passphrase,
        _other_program,
        _nothing_left,
    ],
)
def test_a_dry_run_names_the_check_that_stops_the_real_run(
    rig: _Rig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[_Rig, pytest.MonkeyPatch], str],
) -> None:
    """The dry run rents nothing, exits 1 and gives the reason the real run then refuses with."""
    stops = change(rig, monkeypatch)
    before = dict(vars(rig.journal).get("rows", {}))
    assert _dry_run(monkeypatch) == 1
    said = capsys.readouterr().out
    named = f"dev-org deliver: GH-349 would be refused: {stops}: "
    [verdict] = [line for line in said.splitlines() if line.startswith("dev-org")]
    assert verdict.startswith(named)
    assert _states(said)[stops] == "stops the run"
    assert said.splitlines()[-1] == "nothing was started"
    assert rig.rentals() == []
    assert vars(rig.journal).get("rows", {}) == before
    assert rig.deliver() == 1
    assert verdict.removeprefix(named) in capsys.readouterr().out
    assert rig.rentals() == []


def test_a_dry_run_names_a_missing_journal_and_a_balance_too_low_at_once(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One look shows both, so a person mends them together instead of one per run."""
    _no_journal(rig, monkeypatch)
    _low_balance(rig, monkeypatch)
    assert _dry_run(monkeypatch) == 1
    said = capsys.readouterr().out
    states = _states(said)
    assert (states["balance"], states["spending journal"]) == ("stops the run", "stops the run")
    assert states["money left today"] == "not checked"
    assert "balance is 6.71 USD" in said
    assert "covers 168 hours of every running machine, 6.72 USD" in said
    assert "needs the PostgreSQL operations journal" in said


def test_a_dry_run_that_names_two_places_or_an_unknown_one_is_refused(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _dry_run(monkeypatch, "--node", "targon") == 1
    assert "would be refused: place: --place trajrl and --node targon" in capsys.readouterr().out
    assert _dry_run(monkeypatch, "--place", "moon") == 1
    assert "would be refused: place: unknown place 'moon'" in capsys.readouterr().out
    assert _nothing_happened(rig)


@pytest.mark.parametrize("fails", [False, True])
def test_the_machine_is_ended_and_its_cost_told_whatever_happened(rig: _Rig, *, fails: bool) -> None:
    if fails:
        (rig.folder / "fail").touch()
    assert rig.deliver() == int(fails)
    assert rig.machines() == []
    [(issue, body)] = rig.comments
    assert issue == "GH-349"
    assert "cost unknown" in body
    ended = [row for row in rig.rows if row.get("kind") == "sandbox.ended"]
    assert [row["cost"] for row in ended] == ["cost unknown"]
    [held] = [row for row in rig.journal.rows.values() if row.get("operation") == "spend"]
    assert held["status"] == "unknown"


@pytest.mark.parametrize(
    ("flag", "own_failure"),
    [("fail", "the engine in the sandbox ended with 3"), ("late", "the machine never answered")],
)
def test_a_machine_that_cannot_be_removed_is_named_on_the_issue_with_the_command(
    rig: _Rig, capsys: pytest.CaptureFixture[str], flag: str, own_failure: str
) -> None:
    (rig.folder / flag).touch()
    (rig.folder / "stuck").touch()
    assert rig.deliver() == 1
    [machine] = [room.name for room in rig.machines()]
    [(issue, body)] = rig.comments
    assert issue == "GH-349"
    assert f"{machine} could not be removed. It is still running" in body
    assert f"`trajrl rm {machine} --yes`" in body
    kinds = [row.get("kind") for row in rig.rows]
    assert "sandbox.still_running" in kinds
    assert "sandbox.ended" not in kinds
    said = capsys.readouterr().out
    assert 0 <= said.index(own_failure) < said.index(f"removing the machine {machine} failed too")


def test_a_machine_that_failed_to_start_and_was_removed_is_not_called_running(rig: _Rig) -> None:
    (rig.folder / "late").touch()
    assert rig.deliver() == 1
    assert rig.machines() == []
    [(_, body)] = rig.comments
    assert "still running" not in body


def test_a_delivery_told_to_stop_still_ends_its_machine(rig: _Rig) -> None:
    before = signal.getsignal(signal.SIGTERM)
    (rig.folder / "stop").write_text(str(os.getpid()))
    with pytest.raises(SystemExit):
        rig.deliver()
    assert rig.machines() == []
    assert [issue for issue, _ in rig.comments] == ["GH-349"]
    assert signal.getsignal(signal.SIGTERM) is before


def test_naming_the_rented_place_loads_no_engines_own_library() -> None:
    """Every command loads this module at its start, so a big library here slows them all."""
    asked = "import sys, dev_org.attempts.trajrl_place; print('claude_agent_sdk' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", asked], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"


def test_a_model_key_others_can_read_is_refused_by_its_path(
    rig: _Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    key = forms.sandbox_key_path()
    assert key == pathlib.Path.home() / ".config" / "dev-org-sandbox" / "key"
    key.chmod(0o644)
    assert rig.deliver() == 1
    assert f"the model key must be in {key}" in capsys.readouterr().out
    assert (rig.calls(), rig.local_engines, rig.delivered) == ([], [], [])


# -- the setup script itself, run for real with fake installers (issue #2897) ----------------

#: The system's own programs the setup script may use here; nothing else is on its path.
SYSTEM = ("bash", "cat", "chmod", "cp", "env", "git", "mkdir", "sed", "sh", "tail", "tr")
#: What only root, a network or time could do, played by a line of shell.
PLAYED = {
    "id": "exit 0",
    "runuser": 'shift 3; exec "$@"',
    "install": "exec cp in.bundle mandate.md home/",
    "setsid": "exit 0",
    "sleep": "exit 0",
    "getent": "exit 0",
    "timeout": 'case "$*" in */dev/tcp/*) exit 0 ;; esac; shift; exec "$@"',
}
#: An installer that says what a real one says, and leaves no program.
BROKEN = r"""printf '######  60.0%%\r###### 100.0%%\n' >&2
printf '\033[0;31mno space left on the disk\033[0m\n\n' >&2
exit 4"""
MAKES_A_COMMIT = """[ "$1" = --version ] && exit 0
echo made >made.txt && git add made.txt && git commit --quiet -m "docs: Record the work the machine made"
"""


class _Room:
    """A rented machine played by a folder, where the real setup script runs."""

    def __init__(self, folder: pathlib.Path) -> None:
        self.folder, self.bin, self.home = folder, folder / "bin", folder / "home"
        for made in (folder, self.bin, self.home):
            made.mkdir()
        for name in SYSTEM:
            found = shutil.which(name)
            assert found, name
            (self.bin / name).symlink_to(found)
        fetch = f'for url; do :; done; echo "$url" >>{folder}/fetched; exec cat "{folder}/${{url##*/}}"'
        for name, line in {**PLAYED, "curl": fetch}.items():
            self._program(self.bin / name, line)
        self.installer("install", ".opencode/bin/opencode", MAKES_A_COMMIT)
        self.installer("install.sh", ".local/bin/uv", "exit 0")

    def _program(self, path: pathlib.Path, text: str) -> None:
        path.write_text(f"#!/bin/sh\n{text}\n")
        path.chmod(0o755)

    def play(self, program: str, line: str) -> None:
        """Let the machine answer ``program`` with a line of shell."""
        self._program(self.bin / program, line)

    def installer(self, script: str, program: str, text: str, *, fails_first: bool = False) -> None:
        """Serve an installer that puts ``program`` in the home folder, perhaps only the second time."""
        ready = self.folder / f"{script}-program"
        self._program(ready, text)
        once = f"[ -e {ready}.tried ] || {{ : >{ready}.tried; {BROKEN}; }}\n" if fails_first else ""
        target = self.home / program
        (self.folder / script).write_text(f"{once}mkdir -p {target.parent} && cp {ready} {target}\n")

    def fetched(self) -> list[str]:
        return (self.folder / "fetched").read_text().split()

    def run(self, files: dict[str, bytes], argv: Sequence[str], stdin: bytes) -> ExecResult:
        """Run the sent setup script, its machine-wide folders moved into this one."""
        del stdin
        for name, content in files.items():
            (self.folder / name).write_bytes(content)
        places = {
            "/usr/bin:/bin": self.bin,
            "/home/agent": self.home,
            "/root": self.folder,
            "tmp/opencode.json": self.folder / "opencode.json",
        }
        script = self.folder / sandbox_room.ROOM_FILE
        moved = re.sub("|".join(places), lambda at: str(places[at[0]]), script.read_text())
        script.write_text(moved)
        done = subprocess.run(
            [str(self.bin / argv[0]), *argv[1:]],
            cwd=self.folder,
            env={"PATH": str(self.bin)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        for name in ("out.bundle", "report.json"):
            if (self.folder / name).exists():
                files[name] = (self.folder / name).read_bytes()
        return ExecResult(exit_code=done.returncode, timed_out=False, output_tail=done.stdout)


def _deliver_in(
    room: _Room,
    tmp_path: pathlib.Path,
    events: list[dict[str, object]],
    sandbox: trajrl_adapter.TrajrlAdapter | None = None,
) -> pathlib.Path:
    """Deliver one issue with the real runner, its engine set up by the real script."""
    checkout = tmp_path / "hub"
    _checkout(checkout)
    engine = _engine(FakeSandbox(run=room.run))
    engine.sandbox = sandbox or engine.sandbox
    engine.command = ("bash", sandbox_room.ROOM_FILE, "engy/model", "engy", "https://model.example", "30")
    engine.files = RoomFiles(
        written={sandbox_room.KEY_FILE: KEY, sandbox_room.ROOM_FILE: sandbox_room.ROOM_SCRIPT}
    )
    gateway = GatewayService(board=_Board(), git=_Git(), policy=make_policy(), journal=OperationJournal())
    runner = DeliveryRunner(
        workspace=checkout, gateway=gateway, engine=engine, engine_budget_s=30, event_sink=events.append
    )
    runner.deliver(external_id="GH-2897")
    return checkout


def _recorded_error(events: list[dict[str, object]]) -> str:
    """The reason in the one engine failure the delivery recorded."""
    [recorded] = [event for event in events if event["event_type"] == "session.engine_error"]
    payload = recorded["payload"]
    assert isinstance(payload, dict)
    return str(payload["error"])


@pytest.mark.parametrize(
    ("program", "line", "lacks"),
    [
        ("getent", "exit 2", "look up"),
        ("timeout", 'case "$*" in */dev/tcp/*) exit 124 ;; esac; shift; exec "$@"', "reach"),
    ],
)
def test_a_machine_with_no_internet_is_named_in_the_record_before_any_installer_runs(
    tmp_path: pathlib.Path, program: str, line: str, lacks: str
) -> None:
    room = _Room(tmp_path / "room")
    room.play(program, line)
    (room.bin / "git").unlink()
    room.play("apt-get", f"echo apt-get >>{room.folder}/fetched")
    events: list[dict[str, object]] = []
    with pytest.raises(DeliveryError, match="no Internet on this machine"):
        _deliver_in(room, tmp_path, events)
    said = _recorded_error(events)
    assert f"setup stopped: no Internet on this machine: it cannot {lacks} opencode.ai" in said
    assert not (room.folder / "fetched").exists()


@pytest.mark.parametrize(
    ("answer", "where"),
    [
        ('{"machine": "m-f218cc3b363ea1bd", "size": "2c4g"}', "ran on host m-f218cc3b363ea1bd."),
        ("{}", "ran on a host TrajRL does not name."),
        ("no answer", "ran on a host TrajRL does not name."),
    ],
)
def test_the_record_of_no_internet_names_the_trajrl_machine_and_its_host(
    rig: _Rig, tmp_path: pathlib.Path, answer: str, where: str
) -> None:
    """The real script's own words come back through the TrajRL program, which knows the host."""
    room = _Room(tmp_path / "room")
    room.play("getent", "exit 2")
    files = {sandbox_room.ROOM_FILE: sandbox_room.ROOM_SCRIPT.encode(), sandbox_room.KEY_FILE: b""}
    stopped = room.run(files, ("bash", sandbox_room.ROOM_FILE, "engy/model", "engy", "https://m", "30"), b"")
    (rig.folder / "said").write_text(stopped.output_tail)
    (rig.folder / "egress.json").write_text(answer)
    program = trajrl_place.program_from(
        {
            "pinned program": rig.folder / "trajrl",
            "sign-in date": datetime(2999, 1, 1, tzinfo=UTC),
            "launch policies": ("p",),
        }
    )
    events: list[dict[str, object]] = []
    sandbox = trajrl_adapter.TrajrlAdapter(trajrl_adapter.TrajrlRun(program=program))
    with pytest.raises(DeliveryError):
        _deliver_in(room, tmp_path, events, sandbox)
    [made] = rig.rentals()
    assert (
        f"no Internet on this machine: it cannot look up opencode.ai\nThe TrajRL machine {made[2]} {where}"
        in (_recorded_error(events))
    )
    assert [call for call in rig.calls() if call[0] == "egress"] == [["egress", "--json", made[2]]]


@pytest.mark.parametrize(("script", "program"), [("install", "opencode"), ("install.sh", "uv")])
def test_a_program_that_was_not_installed_is_named_in_the_record_with_the_installers_last_lines(
    tmp_path: pathlib.Path, script: str, program: str
) -> None:
    room = _Room(tmp_path / "room")
    (room.folder / script).write_text(BROKEN)
    events: list[dict[str, object]] = []
    with pytest.raises(DeliveryError, match=f"{program} does not answer --version"):
        _deliver_in(room, tmp_path, events)
    said = _recorded_error(events)
    assert f"setup stopped: {program} does not answer --version after two installs" in said
    assert "(installer exit 4, --version exit 127). The installer's last lines:\nno space left" in said
    assert f"{program}: command not found" in said
    assert "100.0%" not in said


def test_a_failed_install_is_tried_once_more_and_the_delivery_goes_on(tmp_path: pathlib.Path) -> None:
    room = _Room(tmp_path / "room")
    room.installer("install", ".opencode/bin/opencode", MAKES_A_COMMIT, fails_first=True)
    checkout = _deliver_in(room, tmp_path, [])
    opencode, uv = "https://opencode.ai/install", "https://astral.sh/uv/install.sh"
    assert room.fetched() == [opencode, opencode, uv]
    kept = subprocess.run(
        ["git", "-C", str(checkout), "log", "--all", "--format=%s"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "docs: Record the work the machine made" in kept.stdout


def test_a_program_that_never_answers_is_installed_twice_and_no_more(tmp_path: pathlib.Path) -> None:
    room = _Room(tmp_path / "room")
    (room.folder / "install").write_text(BROKEN)
    with pytest.raises(DeliveryError):
        _deliver_in(room, tmp_path, [])
    assert room.fetched() == ["https://opencode.ai/install"] * 2
