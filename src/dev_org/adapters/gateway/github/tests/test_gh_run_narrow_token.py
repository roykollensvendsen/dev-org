"""The ``gh`` runner and the token minting live outside the gateway, in one place.

Every caller of ``gh_app_run`` would otherwise reach all the modules the
gateway reaches, only to run ``gh`` and mint one token (issues #5373, #5480).
The gateway's own client mints through the same function, so there is one
implementation.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from dev_org.adapters.gateway.github.client import GitHubClient
from dev_org.foundation.support import gh_token
from dev_org.service.hosts import gh_app_run

_SRC = Path(gh_token.__file__).parent


def _imported_modules(source: str) -> list[str]:
    """Every module ``source`` imports, by its full dotted name."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            found.extend([base, *(f"{base}.{alias.name}" for alias in node.names)])
        elif isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
    return found


def _gateway_imports(source: str) -> list[str]:
    """The imports in ``source`` that reach the gateway."""
    return [m for m in _imported_modules(source) if f"{m}.".startswith("dev_org.adapters.gateway.")]


def test_gh_app_run_imports_nothing_from_the_gateway() -> None:
    assert _gateway_imports(Path(gh_app_run.__file__).read_text()) == []


def test_gh_token_imports_nothing_from_the_gateway() -> None:
    assert _gateway_imports((_SRC / "gh_token.py").read_text()) == []


def test_the_guard_refuses_the_gateway_import_it_replaced() -> None:
    assert _gateway_imports("from dev_org.adapters.gateway import gh_run\n") != []
    assert _gateway_imports("import dev_org.adapters.gateway.gh_run\n") != []
    assert _gateway_imports("from dev_org.adapters import gateway\n") != []


def test_gh_app_run_mints_through_gh_token(monkeypatch: Any, tmp_path: Path) -> None:
    pem = tmp_path / "app.pem"
    pem.write_text("key")
    seen: list[tuple[int, Path, str]] = []
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gh_app_run.settings, "read_key", lambda _key: "7")
    monkeypatch.setattr(gh_app_run.settings, "PEM_FILE", pem)
    monkeypatch.setattr(gh_token, "installation_token", lambda *a: seen.append(a) or "minted")

    assert gh_app_run.app_token("owner/repo") == "minted"
    assert seen == [(7, pem, "owner/repo")]


def test_mint_finds_the_installation_then_asks_for_its_token() -> None:
    calls: list[tuple[str, str, str]] = []

    def call(method: str, path: str, token: str) -> dict[str, Any]:
        calls.append((method, path, token))
        return {"id": 42} if method == "GET" else {"token": "ghs_x"}

    assert gh_token.mint("o/r", make=lambda: "jwt", call=call) == "ghs_x"
    assert calls == [
        ("GET", "/repos/o/r/installation", "jwt"),
        ("POST", "/app/installations/42/access_tokens", "jwt"),
    ]


def _answer(method: str, _path: str, _token: str) -> dict[str, Any]:
    return {"id": 1} if method == "GET" else {"token": "t"}


def test_the_key_file_token_signs_with_the_key(monkeypatch: Any, tmp_path: Path) -> None:
    pem = tmp_path / "app.pem"
    pem.write_text("the-key")
    signed: list[tuple[int, str]] = []
    monkeypatch.setattr(gh_token, "make_jwt", lambda app_id, key: signed.append((app_id, key)) or "jwt")
    monkeypatch.setattr(gh_token, "_rest", _answer)

    assert gh_token.installation_token(7, pem, "o/r") == "t"
    assert signed == [(7, "the-key"), (7, "the-key")]


def test_the_gateway_client_mints_through_the_same_function(monkeypatch: Any, tmp_path: Path) -> None:
    seen: list[str] = []

    def fake_mint(repo: str, **_parts: Any) -> str:
        seen.append(repo)
        return "minted"

    monkeypatch.setattr(gh_token, "mint", fake_mint)
    client = GitHubClient(app_id=7, private_key_path=tmp_path / "app.pem", repo="o/r")
    assert client.installation_token() == "minted"
    assert seen == ["o/r"]
