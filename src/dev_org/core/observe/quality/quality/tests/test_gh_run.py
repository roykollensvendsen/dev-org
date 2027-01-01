"""``gh_token`` owns the ``gh`` call, and ``gh_auth`` only adds the token (issues #1659, #5480)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.foundation.support import gh_token
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    import pytest

SRC = Path(gh_token.__file__).parent


def _record(calls: list[dict[str, Any]]) -> Any:
    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"command": command, **kwargs})
        return subprocess.CompletedProcess(command, 1, "out", "err")

    return fake_run


def test_run_gh_captures_text_and_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(gh_token.subprocess, "run", _record(calls))

    done = gh_token.run_gh(("gh", "issue", "list"), env={"GH_TOKEN": "t"}, timeout=5)

    assert (done.returncode, done.stdout) == (1, "out")
    assert calls == [
        {
            "command": ["gh", "issue", "list"],
            "capture_output": True,
            "text": True,
            "check": False,
            "timeout": 5,
            "env": {"GH_TOKEN": "t"},
        }
    ]


def test_gh_auth_runs_gh_with_the_app_token(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(gh_token.subprocess, "run", _record(calls))
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gh_app_run, "app_token", lambda repo: f"app-{repo}")

    gh_app_run.run_gh(["gh", "pr", "list"], repo="o/r")

    assert calls[0]["env"].get("GH_TOKEN") == f"app-{'o/r'}"
    assert calls[0]["timeout"] == 30


def test_no_gateway_module_imports_gh_auth() -> None:
    importers = [
        p.name
        for p in sorted((SRC / "gateway").rglob("*.py"))
        if "tests" not in p.relative_to(SRC / "gateway").parts
        and "dev_org.service.hosts.gh_auth" in p.read_text("utf-8")
    ]
    assert importers == []


def test_gateway_and_gh_auth_form_no_module_cycle() -> None:
    profile = quality_profile.load(SRC.parents[1])
    doc = quality.measure(SRC, None, adapter=PythonAdapter(), profile=profile)
    assert ["gateway", "gh_auth"] not in [sorted(c) for c in doc["system"]["module_cycles"]]
