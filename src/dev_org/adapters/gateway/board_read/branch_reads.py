"""The files each pushed dev-org branch with no open pull request changed (issue #6869).

BOARD-R16 and DEL-R15 hold a ready issue while such a branch holds one of its
files. This read lists the repository's ``devorg/`` branches, keeps those no
open pull request comes from and whose issue is still open, and asks GitHub
which files each changed against main. Best effort: a failed read holds nothing.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.model.board.board_holds import DEVORG_BRANCH_PREFIX, branches_without_pr
from dev_org.model.names.branches import MAIN_BRANCH

if TYPE_CHECKING:
    import collections.abc

    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner


def pushed_branch_files(
    gh_path: str,
    repo: str,
    prs: list[dict[str, object]],
    *,
    wanted: collections.abc.Callable[[str], bool],
    run: GhRunner,
) -> dict[str, frozenset[str]]:
    """Each ``devorg/`` branch with no open pull request that ``wanted`` keeps, to its changed files."""
    branches = _branch_names(gh_path, repo, run=run)
    kept = [name for name in branches_without_pr(branches, prs) if wanted(name)]
    return {name: _changed(gh_path, repo, name, run=run) for name in kept}


def _branch_names(gh_path: str, repo: str, *, run: GhRunner) -> list[str]:
    """The names of the repository's ``devorg/`` branches, or none when GitHub does not say."""
    refs = _answer(gh_path, repo, f"repos/{repo}/git/matching-refs/heads/{DEVORG_BRANCH_PREFIX}", run=run)
    items = refs if isinstance(refs, list) else []
    refs_read = [str(item.get("ref") or "") for item in items if isinstance(item, dict)]
    return [ref.removeprefix("refs/heads/") for ref in refs_read]


def _changed(gh_path: str, repo: str, branch: str, *, run: GhRunner) -> frozenset[str]:
    """The files ``branch`` changed against main, or none when GitHub does not say."""
    compared = _answer(gh_path, repo, f"repos/{repo}/compare/{MAIN_BRANCH}...{branch}", run=run)
    files = compared.get("files") if isinstance(compared, dict) else None
    items = files if isinstance(files, list) else []
    return frozenset(
        str(item["filename"]) for item in items if isinstance(item, dict) and item.get("filename")
    )


def _answer(gh_path: str, repo: str, path: str, *, run: GhRunner) -> object:
    """GitHub's parsed answer to one ``gh api`` read, or None when it failed."""
    try:
        probe = run([gh_path, "api", path], repo=repo)
        return json.loads(probe.stdout) if probe.returncode == 0 else None
    except OSError, subprocess.SubprocessError, ValueError, TypeError:
        return None
