"""The gateway owns how ``gh`` is run, and no longer imports ``gh_auth`` back (issue #1659).

Before, ``gh_auth`` imported the GitHub adapter while two gateway modules
imported ``run_gh`` from ``gh_auth``, a module cycle the quality report named.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import gh_auth
from dev_org.gateway import dependency_reads, gh_run, scenario_watch

if TYPE_CHECKING:
    import pytest

GATEWAY = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "gateway"

#: The stand-in installation token the test mints, prefixed to the repository.
MINTED = "minted-for-"


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_no_gateway_module_imports_gh_auth() -> None:
    importers = [
        str(path.relative_to(GATEWAY))
        for path in sorted(GATEWAY.rglob("*.py"))
        if any(name == "dev_org.gh_auth" or name.startswith("dev_org.gh_auth.") for name in _imports(path))
    ]
    assert importers == []


def test_the_gateway_readers_and_gh_auth_share_the_gateway_run_gh() -> None:
    assert vars(dependency_reads)["run_gh"] is gh_run.run_gh
    assert vars(scenario_watch)["run_gh"] is gh_run.run_gh
    assert gh_auth.run_gh is gh_run.run_gh


def test_run_gh_carries_the_app_token_and_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gh_run, "app_token", lambda repo: MINTED + repo)
    seen: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen["command"] = command
        seen.update(kwargs)
        return subprocess.CompletedProcess(command, 4, "", "boom")

    monkeypatch.setattr(subprocess, "run", fake_run)

    done = gh_run.run_gh(("gh", "issue", "list"), repo="o/r", timeout=5)

    assert done.returncode == 4
    assert seen["command"] == ["gh", "issue", "list"]
    assert seen["check"] is False
    assert seen["timeout"] == 5
    env = seen["env"]
    assert isinstance(env, dict)
    assert env["GH_TOKEN"] == MINTED + "o/r"
