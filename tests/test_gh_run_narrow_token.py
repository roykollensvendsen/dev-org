"""The small ``gh`` runner mints its token through the narrow client, never the adapter.

Every caller of ``gateway/gh_run.py`` would otherwise reach the whole GitHub
adapter, its board and its pull request code, only to mint one token
(issue #5373).
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.gateway import gh_run

if TYPE_CHECKING:
    import pytest

_GH_RUN = Path(gh_run.__file__)


def _imports(source: str) -> list[tuple[str, list[str]]]:
    """Each import in ``source`` as its module and the names it takes."""
    found: list[tuple[str, list[str]]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            found.append((node.module or "", [alias.name for alias in node.names]))
        elif isinstance(node, ast.Import):
            found.extend((alias.name, []) for alias in node.names)
    return found


def _wide_imports(source: str) -> list[str]:
    """The imports in ``source`` that reach the adapter or the whole GitHub package."""
    wide: list[str] = []
    for module, names in _imports(source):
        if module == "dev_org.gateway.github" or "GitHubAdapter" in names:
            wide.append(module)
        if module == "dev_org.gateway" and "github" in names:
            wide.append(module)
    return wide


def test_the_gh_runner_imports_neither_the_adapter_nor_the_github_package() -> None:
    assert _wide_imports(_GH_RUN.read_text()) == []


def test_the_guard_refuses_the_adapter_import_it_replaced() -> None:
    assert _wide_imports("from dev_org.gateway.github import GitHubAdapter\n") == ["dev_org.gateway.github"]
    assert _wide_imports("import dev_org.gateway.github\n") == ["dev_org.gateway.github"]
    assert _wide_imports("from dev_org.gateway import github\n") == ["dev_org.gateway"]


def test_the_runner_mints_through_the_narrow_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[tuple[int, Path, str]] = []

    class _Client:
        def __init__(self, *, app_id: int, private_key_path: Path, repo: str) -> None:
            seen.append((app_id, private_key_path, repo))

        def installation_token(self) -> str:
            return "minted"

    monkeypatch.setattr(gh_run, "GitHubClient", _Client)
    pem = tmp_path / "app.pem"
    assert gh_run.installation_token(7, pem, "owner/repo") == "minted"
    assert seen == [(7, pem, "owner/repo")]
