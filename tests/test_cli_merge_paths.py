"""Every way out of the ``merge`` command, against a fake GitHub (issue #2416).

The command's own code is run as it is: only the GitHub adapter is a fake,
standing in as the gateway too, so the real merge service decides. No test
reaches the network.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

import pytest

from dev_org.core.merge.gate import merge_pass
from dev_org.entries.commands import merge as merge_command
from dev_org.service import settings
from dev_org.service.loop import service
from dev_org.service.loop.cli_errors import CliError
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path

SHA = "a" * 40


class FakeAdapter:
    """The GitHub reads and writes the merge command and its service use."""

    def __init__(self, prs: list[dict[str, object]], *, failing_reads: bool = False) -> None:
        self.prs = prs
        self.failing_reads = failing_reads
        self.armed: list[str] = []
        self.disarmed: list[str] = []

    def branch_protection(self) -> dict[str, object]:
        if self.failing_reads:
            msg = "GitHub answered 502"
            raise RuntimeError(msg)
        return {"required_checks": ["test"], "strict": True}

    def list_open_prs(self) -> list[dict[str, object]]:
        return self.prs

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        if pr == "7":
            msg = "reviews unreadable"
            raise RuntimeError(msg)
        return [{"user": "reviewer", "state": "APPROVED", "commit_id": SHA}]

    def pr_files(self, *, pr: str) -> list[str]:
        if pr == "7":
            msg = "diff unreadable"
            raise RuntimeError(msg)
        return ["docs/note.md"]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        states = {str(raw["number"]): raw["state"] for raw in self.prs}
        return {"state": states.get(pr, "clean"), "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str = "", context: object = None) -> None:
        del actor, context
        self.armed.append(pr)

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.disarmed.append(pr)

    def rebase_pr(self, *, pr: str) -> bool:
        del pr
        return True

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def main_head_sha(self) -> str:
        return SHA


class BrokenDisarm(FakeAdapter):
    """A GitHub that refuses to list the PRs when the off switch disarms them."""

    def list_open_prs(self) -> list[dict[str, object]]:
        msg = "GitHub answered 401"
        raise RuntimeError(msg)


def _pr(number: str, **extra: object) -> dict[str, object]:
    pr: dict[str, object] = {
        "number": number,
        "title": f"docs: note {number}",
        "branch": f"devorg/{number}-note",
        "head_sha": SHA,
        "state": "clean",
        "mergeable": "MERGEABLE",
        "checks": "success",
        "labels": [],
        "body": f"Closes #{number}",
    }
    pr.update(extra)
    return pr


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the command's state, trace and likeness memory in the test folder."""
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    return tmp_path


def _use(monkeypatch: pytest.MonkeyPatch, adapter: FakeAdapter | None) -> None:
    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: adapter)
    monkeypatch.setattr(merge_gateway, "merge_gateway", lambda given, **_kw: given)


def _args(state: Path, **flags: object) -> argparse.Namespace:
    return argparse.Namespace(repo="owner/repo", state=state / "merge-state.json", **flags)


def _run(state: Path, capsys: pytest.CaptureFixture[str], **flags: object) -> tuple[int, str]:
    code = merge_command.merge(_args(state, **flags))
    return code, capsys.readouterr().out


def _live(state: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """End the shadow period so a pass arms for real."""
    code, _ = _run(state, capsys, shadow=0)
    assert code == 0


def test_a_gated_pr_is_armed_and_named(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5")])
    _use(monkeypatch, adapter)
    _live(isolated, capsys)
    code, out = _run(isolated, capsys)
    assert code == 0
    assert out.startswith("dev-org merge: armed auto-merge for PR #5")
    assert adapter.armed == ["5"]
    events = [json.loads(line)["event_type"] for line in (isolated / "follow.jsonl").read_text().splitlines()]
    assert "merge.armed" in events


def test_a_pr_a_gate_refuses_is_passed_over_with_its_reason(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("6", labels=["needs:human"])])
    _use(monkeypatch, adapter)
    _live(isolated, capsys)
    code, out = _run(isolated, capsys)
    assert (code, out) == (
        0,
        (
            "dev-org merge: no mergeable PR; passed over #6 "
            "(a PR the operator holds back with needs:human is never armed)\n"
        ),
    )
    assert adapter.armed == []


def test_a_conflicted_pr_is_passed_over(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("8", state="dirty", mergeable="CONFLICTING")])
    _use(monkeypatch, adapter)
    _live(isolated, capsys)
    code, out = _run(isolated, capsys)
    assert (code, out) == (0, "dev-org merge: no mergeable PR; passed over #8 (it has a rebase conflict)\n")
    assert adapter.armed == []


def test_nothing_to_merge_says_so(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _use(monkeypatch, FakeAdapter([]))
    _live(isolated, capsys)
    code, out = _run(isolated, capsys)
    assert (code, out) == (0, "dev-org merge: no open PR\n")


def test_unreadable_reviews_and_diff_count_as_none(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("7")])
    _use(monkeypatch, adapter)
    _live(isolated, capsys)
    code, out = _run(isolated, capsys)
    assert code == 0
    assert "#7" in out
    assert adapter.armed == []


def test_shadow_mode_arms_nothing(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5")])
    _use(monkeypatch, adapter)
    code, out = _run(isolated, capsys, shadow=2)
    assert (code, out) == (0, "dev-org merge: automatic merging is on; shadow rounds 0/2; armed PR: none.\n")
    code, out = _run(isolated, capsys)
    assert code == 0
    assert out.startswith("dev-org merge: would merge PR #5 (shadow round 1/2")
    assert adapter.armed == []


def test_a_pass_while_switched_off_merges_nothing(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _use(monkeypatch, None)
    code, out = _run(isolated, capsys, off=True)
    assert (code, out) == (0, "dev-org merge: automatic merging is off.\n")
    adapter = FakeAdapter([_pr("5")])
    _use(monkeypatch, adapter)
    code, out = _run(isolated, capsys)
    assert (code, out) == (0, "dev-org merge: automatic merging is switched off\n")
    assert adapter.armed == []


def test_off_disarms_live_prs_and_on_resumes(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5", auto_merge_armed=True)])
    _use(monkeypatch, adapter)
    code, out = _run(isolated, capsys, off=True)
    assert code == 0
    assert out == "dev-org merge: automatic merging is off.\ndev-org merge: disarmed PR(s): #5\n"
    assert adapter.disarmed == ["5"]
    code, out = _run(isolated, capsys, on=True)
    assert code == 0
    assert out.startswith("dev-org merge: automatic merging is on;")
    code, out = _run(isolated, capsys, status=True)
    assert code == 0
    assert out.startswith("dev-org merge: automatic merging is on;")


def test_off_still_switches_off_when_disarming_fails(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _use(monkeypatch, BrokenDisarm([]))
    code, out = _run(isolated, capsys, off=True)
    assert code == 0
    assert out == (
        "dev-org merge: could not disarm live PRs: GitHub answered 401\n"
        "dev-org merge: automatic merging is off.\n"
    )


def test_without_github_credentials_the_pass_is_refused(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _use(monkeypatch, None)
    with pytest.raises(CliError, match="GitHub cannot be reached"):
        merge_command.merge(_args(isolated))
    assert vars(merge_command)["_merge_pass"](_args(isolated), quiet=True) == 1
    assert capsys.readouterr().out == ""


def test_an_unreadable_pr_list_arms_nothing(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5")], failing_reads=True)
    _use(monkeypatch, adapter)
    with pytest.raises(CliError, match="the pull requests cannot be read"):
        merge_command.merge(_args(isolated))
    assert adapter.armed == []
    assert capsys.readouterr().out == ""


def test_the_adapter_needs_the_app_id_and_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "read_key", lambda _key: "")
    assert merge_gateway.merge_adapter("owner/repo") is None
    monkeypatch.setattr(settings, "read_key", lambda _key: "123")
    monkeypatch.setattr(settings, "PEM_FILE", tmp_path / "missing.pem")
    assert merge_gateway.merge_adapter("owner/repo") is None
