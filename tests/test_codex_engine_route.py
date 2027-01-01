"""Codex delivers an issue on the operator's ChatGPT login, under its own cap (issue #5077)."""

from __future__ import annotations

import json
import subprocess
import textwrap
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents import registry
from dev_org.adapters.agents.codex_adapter import CODEX_VERSION
from dev_org.core.delivery.steps.delivery.messages import delivery_trailers
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.adapter_contracts.engine import EngineError
from dev_org.service import settings
from dev_org.service.delivery import engine_choice

if TYPE_CHECKING:
    import pathlib

_FAKE_CODEX = """\
#!/bin/sh
if [ "$1" = "--version" ]; then echo "codex-cli {version}"; exit 0; fi
cat > /dev/null
echo 'a diagnostic line'
echo '{{"type": "thread.started", "thread_id": "th-1"}}'
echo 'change' > done.txt
git add done.txt
git -c user.name=t -c user.email=t@e commit -q -m "feat: a change"
echo '{{"type": "item.completed"}}'
"""


def _fake_codex(bin_dir: pathlib.Path, version: str) -> None:
    bin_dir.mkdir()
    script = bin_dir / "codex"
    script.write_text(textwrap.dedent(_FAKE_CODEX.format(version=version)), encoding="utf-8")
    script.chmod(0o755)


def _workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(work),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@e",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "a",
        ],
        check=True,
    )
    return work


def _task() -> Task:
    return Task(
        id="t-GH-5077",
        organization_id="o",
        project_id="p",
        external_id="GH-5077",
        title="Codex delivers",
        priority="P2",
    )


def _attempt() -> Attempt:
    return Attempt(id="att-1", task_id="t-GH-5077")


def test_an_engine_codex_issue_is_delivered_by_the_fake_codex(tmp_path, monkeypatch):
    _fake_codex(tmp_path / "bin", CODEX_VERSION)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{__import__('os').environ['PATH']}")
    work = _workspace(tmp_path)
    choice = engine_choice.loop_engine_choice(
        issue="5077",
        labels=["engine:codex"],
        configured="opencode",
        ledger=tmp_path / "ledger.jsonl",
        cap=3,
        today="2026-12-27",
    )
    assert choice.engine == "codex"
    spec = registry.lookup(choice.engine)
    assert spec is not None
    assert spec.own_login
    adapter = spec.build(registry.EngineBuild(trace_path=tmp_path / "trace.jsonl"))
    attempt = _attempt()
    sha = adapter.deliver_issue(_task(), attempt, "mandate", "60s", str(work))
    head = subprocess.run(
        ["git", "-C", str(work), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    assert sha == head.stdout.strip()
    assert attempt.engine_session_id == "th-1"
    assert adapter.session_usage() is None
    trailers = delivery_trailers(
        issue="5077", attempt="att-1", engine=spec.traced_as(adapter), model="x", session="s"
    )
    assert "Engine: codex" in trailers.splitlines()


def test_a_different_codex_version_is_refused_clearly(tmp_path, monkeypatch):
    _fake_codex(tmp_path / "bin", "0.1.0")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{__import__('os').environ['PATH']}")
    adapter = registry.lookup("codex").build(registry.EngineBuild(trace_path=tmp_path / "t"))
    with pytest.raises(EngineError, match=r"codex-cli 0\.1\.0.*pinned to 0\.180\.0"):
        adapter.deliver_issue(_task(), _attempt(), "m", "b", str(_workspace(tmp_path)))


def test_registering_codex_keeps_claude_code_as_the_escalation_engine():
    assert registry.lookup("codex") is not None
    capped = registry.capped_engine()
    assert capped is not None
    assert capped.name == "claude-code"


def test_codex_has_its_own_daily_cap_counted_apart_from_claude_code(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text("[codex]\ndaily_attempts = 2\n", encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", config)
    assert settings.codex_daily_attempts() == 2
    ledger = tmp_path / "ledger.jsonl"
    claude = [{"issue": "1", "engine": "claude-code", "outcome": "complete", "day": "d"}] * 5
    ledger.write_text("".join(json.dumps(e) + "\n" for e in claude), encoding="utf-8")

    def choose() -> str:
        found = engine_choice.loop_engine_choice(
            issue="9", labels=["engine:codex"], configured="opencode", ledger=ledger, cap=3, today="d"
        )
        return found.engine

    assert choose() == "codex"
    with ledger.open("a", encoding="utf-8") as handle:
        handle.writelines(
            json.dumps({"issue": "8", "engine": "codex", "outcome": "complete", "day": "d"}) + "\n"
            for _ in range(2)
        )
    assert choose() == "opencode"


def test_codex_cap_defaults_to_twenty(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", tmp_path / "missing.toml")
    assert settings.codex_daily_attempts() == 20


def test_the_engines_page_says_how_to_route_to_codex_and_its_cap():
    page = (__import__("pathlib").Path(__file__).parents[1] / "docs" / "engines.md").read_text(
        encoding="utf-8"
    )
    section = page.split("## Send an issue to Codex", 1)[1].split("\n## ", 1)[0]
    for words in ("`engine:codex`", "daily_attempts", "[codex]", "20 when not set", "unknown, never as zero"):
        assert words in section
