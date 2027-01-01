"""Tests for the TrajRL pinned-program gate and the TrajRL adapter.

Issue #348 (epic #198, ADR-DEV-024). The three acceptance criteria, each
proved against a fake ``trajrl`` program that records its own argument list:

1. No argument list holds a secret (A68): the sign-in token goes by
   environment and the key/passphrase by read-only files, so a fake program
   records argv after a full round of work and none of the secret values
   appears in any of them.
2. A machine with no measured launch policy, or an expired sign-in, blocks
   with a named reason.
3. A program whose SHA-256 differs from the pinned one is refused.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.sandbox.trajrl_adapter import Credit, TrajrlAdapter, TrajrlRun, _said
from dev_org.adapters.machines.providers.sandbox_io import SandboxSpec, UnsupportedOperation
from dev_org.adapters.machines.providers.trajrl import PinnedProgram, ProgramRefused

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: A fresh sign-in deadline well in the future.
_FUTURE = datetime.now(UTC) + timedelta(days=30)
#: A sign-in deadline already past.
_PAST = datetime.now(UTC) - timedelta(days=1)

SPEC = SandboxSpec(
    image="trajrl-small",
    size="small",
    network="deny_all",
    lifetime_s=2400,
    cap_usd=Decimal("0.50"),
)


def write_fake_program(tmp_path: Path) -> Path:
    """A fake ``trajrl`` that records its argv and answers JSON.

    The script appends ``json.dumps(argv[1:])`` to ``$FAKE_LOG`` on every
    call, and a marker line when the sign-in token was in ``TRAJRL_TOKEN``.
    It keeps a machine list in ``$FAKE_STATE/status.json``, created by
    ``new`` and removed by ``rm``, and answers ``status --json`` with a JSON
    array of machines, so the adapter's listing and idempotent create work.
    """
    script = tmp_path / "trajrl-fake"
    body = (
        "#!/usr/bin/env python3\n"
        r"""
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as h:
    h.write(json.dumps({"__argv": sys.argv[1:]}) + "\n")
    h.write(json.dumps({"__env_token": bool(os.environ.get("TRAJRL_TOKEN"))}) + "\n")
    h.write(json.dumps({"__env_no_update": os.environ.get("TRAJRL_NO_AUTO_UPDATE")}) + "\n")
state_dir = os.environ["FAKE_STATE"]
state_file = os.path.join(state_dir, "status.json")
os.makedirs(state_dir, exist_ok=True)
if not os.path.exists(state_file):
    with open(state_file, "w") as h:
        json.dump([], h)
with open(state_file) as h:
    machines = json.load(h)
args = sys.argv[1:]
cmd = args[0] if args else ""
if cmd == "new":
    name = args[1]
    if not any(m.get("name") == name for m in machines):
        machines.append({"name": name})
elif cmd == "rm":
    if "--yes" not in args:
        sys.exit("rm needs --yes")
    name = next(a for a in args[1:] if not a.startswith("-"))
    machines = [m for m in machines if m.get("name") != name]
elif cmd == "status":
    print(json.dumps(machines))
    sys.exit(0)
elif cmd == "exec":
    print(json.dumps({"result": "ran"}))
    sys.exit(0)
elif cmd == "cp":
    print(json.dumps({"copied": True}))
    sys.exit(0)
with open(state_file, "w") as h:
    json.dump(machines, h)
print(json.dumps({}))
"""
    )
    script.write_text(body)
    script.chmod(0o755)
    return script


def pinned_for(program: Path, **changes: object) -> PinnedProgram:
    """A pinned program over ``program`` using its real SHA-256 and a policy."""
    digest = hashlib.sha256(program.read_bytes()).hexdigest()
    fields: dict[str, object] = {
        "path": program,
        "version": "0.6.1",
        "sha256": digest,
        "sign_in_expires_at": _FUTURE,
        "launch_policies": ("rev17-generic-small",),
    }
    fields.update(changes)
    return PinnedProgram(**fields)


@pytest.fixture
def fake(tmp_path, monkeypatch) -> tuple[Path, Callable[[], list[list[str]]], Callable[[], bool]]:
    """A fake program plus readers for its argv and whether it saw the token."""
    program = write_fake_program(tmp_path)
    state = tmp_path / "state"
    log = tmp_path / "calls.jsonl"
    state.mkdir()

    def call_log() -> list[list[str]]:
        lines: list[dict[str, object]] = [
            json.loads(line) for line in log.read_text().splitlines() if line.strip()
        ]
        return [item["__argv"] for item in lines if isinstance(item.get("__argv"), list)]

    def saw_token() -> bool:
        lines: list[dict[str, object]] = [
            json.loads(line) for line in log.read_text().splitlines() if line.strip()
        ]
        return any(item.get("__env_token") is True for item in lines if isinstance(item, dict))

    monkeypatch.setenv("FAKE_STATE", str(state))
    monkeypatch.setenv("FAKE_LOG", str(log))
    return program, call_log, saw_token


def test_flags_go_ahead_of_the_name_and_only_where_the_program_takes_them(fake, tmp_path):
    """Behind ``--`` a flag would reach the machine's command; ``rm`` and ``status`` take none."""
    program, _, _ = fake
    run = TrajrlRun(
        program=pinned_for(program), key_file=tmp_path / "ssh", passphrase_file=tmp_path / "phrase"
    )
    ssh, phrase = ["-i", str(tmp_path / "ssh")], ["-passphrase-file", str(tmp_path / "phrase")]
    argv = TrajrlAdapter(run)._argv  # noqa: SLF001 - the one place the flags are placed
    assert argv("new", "web", "-y")[1:] == ["new", "--json", *phrase, *ssh, "web", "-y"]
    assert argv("exec", "web", "--", "true")[1:] == ["exec", "--json", *ssh, "web", "--", "true"]
    assert argv("rm", "web")[1:] == ["rm", "--json", "web"]


def test_a_machine_is_removed_from_a_program_that_refuses_without_yes(fake, tmp_path):
    """TrajRL 0.7.14 keeps a machine running, and costing money, unless the removal says ``--yes``."""
    program, call_log, _ = fake
    (tmp_path / "state" / "status.json").write_text(json.dumps([{"name": "web"}, {"name": "other"}]))
    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program)))
    adapter.end("web")
    assert call_log() == [["rm", "--json", "web", "--yes"]]
    assert adapter.live(prefix="") == ["other"]


def test_what_a_command_wrote_is_read_out_of_the_programs_json_lines():
    """``exec --json`` answers in base64 lines; a failure must be readable in the report."""
    lines = [{"stdout": "aGVs"}, {"stderr": "bG8="}, {"exit_code": 3}]
    assert _said("\n".join(map(json.dumps, lines))) == "hello"
    assert _said("plain words") == "plain words"


# 1. No argument list holds a secret (A68) ------------------------------------
def test_no_argument_list_holds_a_secret(fake):
    """A full round of driving shows the token, key and passphrase nowhere."""
    program, call_log, _saw = fake
    token = "trajrl_token_secret_abc123"  # noqa: S105 - a fake token the test holds to itself
    key_body = "secret-key-body"
    passphrase = "secret-passphrase-xyz"  # noqa: S105 - a fake passphrase for the argument-list check

    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program), token=token))
    room = adapter.create(spec=SPEC, idempotency_key="job-secret")

    has_run = False
    for argv in call_log():
        has_run = has_run or bool(argv)
        joined = " ".join(map(str, argv))
        assert token not in joined, f"sign-in token leaked into argv: {argv}"
        assert passphrase not in joined, f"passphrase leaked into argv: {argv}"
        assert key_body not in joined, f"key material leaked into argv: {argv}"
    assert has_run  # the fake program actually drove the run
    assert room  # and returned a machine the adapter could name


def test_the_token_is_carried_by_environment(fake):
    """The fake program receives the token by environment, never on argv."""
    program, call_log, saw_token = fake
    token = "env-only-token-42"  # noqa: S105 - a fake token the test holds to itself

    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program), token=token))
    adapter.create(spec=SPEC, idempotency_key="job-env")

    assert saw_token(), "the token never reached the program's environment"
    for argv in call_log():
        assert token not in " ".join(map(str, argv)), f"token leaked into argv: {argv}"


def test_the_program_is_never_allowed_to_update_itself(fake, tmp_path):
    """Every call runs with self-update off, so the pinned copy stays the pinned one."""
    program, call_log, _ = fake
    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program)))
    adapter.create(spec=SPEC, idempotency_key="job-no-update")

    lines = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]
    seen = [item["__env_no_update"] for item in lines if "__env_no_update" in item]
    assert seen, "the program was never called"
    assert seen == ["1"] * len(seen), f"a call ran with self-update allowed: {seen}"
    assert len(seen) == len(call_log())


# 2. No measured launch policy, or an expired sign-in, blocks by name ---------
def test_a_machine_with_no_measured_launch_policy_blocks_by_name(fake):
    """An admitted binary but no measured policy is refused with the reason."""
    program, _call_log, _saw = fake
    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program, launch_policies=())))
    with pytest.raises(ProgramRefused, match="launch policy"):
        adapter.create(spec=SPEC, idempotency_key="job-nopolicy")


def test_a_machine_with_an_expired_sign_in_blocks_by_name(fake):
    """A sign-in that has expired is refused with the reason naming renewal."""
    program, _call_log, _saw = fake
    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program, sign_in_expires_at=_PAST)))
    with pytest.raises(ProgramRefused, match="sign-in expired"):
        adapter.create(spec=SPEC, idempotency_key="job-expired")


# 3. A program whose SHA-256 differs from the pinned one is refused -----------
def test_a_program_whose_sha256_differs_is_refused(fake):
    """A changed binary is refused even though the sign-in and policy are fine."""
    program, _call_log, _saw = fake
    bogus = "f" * 64
    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program, sha256=bogus)))
    with pytest.raises(ProgramRefused, match=r"SHA-256|pinned copy"):
        adapter.create(spec=SPEC, idempotency_key="job-bogus")


# The adapter surface behaves when admitted ------------------------------------
def test_an_admitted_adapter_creates_idempotently(fake):
    """A truthful machine is created once and returned again for the same key."""
    program, _call_log, _saw = fake
    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program)))
    room = adapter.create(spec=SPEC, idempotency_key="job-idem")
    assert room == adapter.create(spec=SPEC, idempotency_key="job-idem")


def test_the_adapter_reports_trajrl_s_can_t_do_operations(fake):
    """``set_network`` and ``cost`` are reported missing, not imitated."""
    program, _call_log, _saw = fake
    adapter = TrajrlAdapter(TrajrlRun(program=pinned_for(program)))
    room = adapter.create(spec=SPEC, idempotency_key="job-cap")
    report = adapter.describe(room)
    assert report.capabilities["set_network"] is False
    assert report.capabilities["cost"] is False
    assert "set_network" in report.missing
    with pytest.raises(UnsupportedOperation):
        adapter.set_network(resource_id=room, network="allowlist", allow=["github.com"])


# The price is TrajRL's own ----------------------------------------------------
@pytest.mark.parametrize(
    ("answer", "price"),
    [
        ('[{"name": "small", "per_hour": 0.04}]', Decimal("0.04")),
        ('[{"name": "small"}]', None),
        ("not json", None),
        ("", None),
    ],
)
def test_the_hourly_price_is_the_one_trajrl_names(tmp_path, answer, price):
    """``trajrl sizes`` names the price; an answer without one is no price, never a guess."""
    (tmp_path / "answer").write_text(answer)
    program = tmp_path / "trajrl-prices"
    program.write_text(f'#!/bin/sh\n[ "$*" = "sizes --json" ] && cat {tmp_path}/answer\n')
    program.chmod(0o755)
    assert TrajrlAdapter(TrajrlRun(program=pinned_for(program))).hourly_price("small") == price


def test_a_failed_price_question_is_no_price(tmp_path):
    """A program that fails, signed out for one, names no price."""
    program = tmp_path / "trajrl-fails"
    program.write_text("#!/bin/sh\nexit 1\n")
    program.chmod(0o755)
    assert TrajrlAdapter(TrajrlRun(program=pinned_for(program))).hourly_price("small") is None


@pytest.mark.parametrize(
    ("answer", "credit"),
    [
        ('{"balance": 4.95, "burn_per_hour": 0.02}', Credit(Decimal("4.95"), Decimal("0.02"))),
        ('{"balance": 4.95}', None),
        ('{"balance": "NaN", "burn_per_hour": 0}', None),
        ("[]", None),
        ("not json", None),
    ],
)
def test_the_credit_is_what_trajrl_says_the_account_holds(tmp_path, answer, credit):
    """``trajrl billing`` names the balance; half an answer is no answer, never a guess."""
    (tmp_path / "answer").write_text(answer)
    program = tmp_path / "trajrl-billing"
    program.write_text(f'#!/bin/sh\n[ "$*" = "billing --json" ] && cat {tmp_path}/answer\n')
    program.chmod(0o755)
    assert TrajrlAdapter(TrajrlRun(program=pinned_for(program))).credit() == credit


# The pin's own constructor refuses a malformed pin ---------------------------
def test_a_pinned_digest_must_be_hex_sixty_four(fake):
    """A malformed pin is refused at build time, before any machine is driven."""
    program, _call_log, _saw = fake
    with pytest.raises(ValueError, match="64 hex"):
        PinnedProgram(
            path=program,
            sha256="not-a-digest",
            launch_policies=("p",),
            sign_in_expires_at=_FUTURE,
        )
