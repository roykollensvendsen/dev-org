"""``gh_auth`` builds the token's environment from a source it is given (issue #5308)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.foundation.support import gh_token
from dev_org.service import settings
from dev_org.service.hosts import gh_app_run, gh_auth

if TYPE_CHECKING:
    import pytest


def _imports(module: object) -> set[str]:
    tree = ast.parse(Path(str(getattr(module, "__file__", ""))).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_gh_auth_imports_nothing_from_the_gateway() -> None:
    assert not [name for name in _imports(gh_auth) if name.startswith("dev_org.adapters.gateway")]


def test_the_token_comes_from_the_source_the_caller_gives(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pem = tmp_path / "app.pem"
    pem.write_text("key", encoding="utf-8")
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    monkeypatch.setattr(settings, "read_key", lambda _name: "7")
    monkeypatch.setattr(gh_auth, "_minted", {})
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    asked: list[tuple[int, Path, str]] = []

    def source(app_id: int, key: Path, repo: str) -> str:
        asked.append((app_id, key, repo))
        return "minted"

    monkeypatch.setattr(gh_token, "installation_token", source)

    assert gh_app_run.gh_env("o/r").get("GH_TOKEN") == source(7, pem, "o/r")
    asked.pop()
    assert asked == [(7, pem, "o/r")]


def test_gh_auth_imports_no_other_dev_org_module() -> None:
    assert not [name for name in _imports(gh_auth) if name.startswith("dev_org")]


def test_gh_auth_reuses_the_token_its_source_gave(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gh_auth, "_minted", {})
    tokens = iter(["first", "second"])

    assert gh_auth.app_token("o/r", lambda: next(tokens)) == "first"
    assert gh_auth.app_token("o/r", lambda: next(tokens)) == "first"


def test_the_gateway_runner_carries_the_token_gh_auth_chose(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, str] | None] = []
    monkeypatch.setattr(gh_token, "run_gh", lambda _cmd, *, env, **_rest: seen.append(env))
    monkeypatch.setattr(gh_app_run, "app_token", "app-{}".format)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    gh_app_run.run_gh(["gh", "pr", "list"], repo="o/r")

    assert seen[0] is not None
    assert seen[0].get("GH_TOKEN") == gh_app_run.app_token("o/r")
