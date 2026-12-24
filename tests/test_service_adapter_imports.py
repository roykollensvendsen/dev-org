"""The service may not gain an import of an adapter (issue #3825, part of epic #3322).

Epic #3322 wants the core, the service included, to know no adapter. The
service still imports several from ``dev_org.agents`` and ``dev_org.gateway``,
and the slices that remove them take several deliveries. Until then this
ratchet stops the count from growing: it reads ``service.py`` at the
merge-base with main and in the checkout, and fails when the checkout imports
an adapter module more often than main did. The bar is always the merge-base,
the reasoning of ADR-DEV-035, so the cleanup slices share no record file and a
removed import becomes the next branch's bar by itself.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
from collections import Counter

import pytest

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The guarded file, relative to the root.
SERVICE = "src/dev_org/service.py"
#: The packages whose modules are adapters the service should not know.
ADAPTER_PACKAGES = ("dev_org.agents", "dev_org.gateway", "dev_org.machines")
#: The names main may have, tried in order, to find where a branch started.
MAINLINES = ("origin/main", "main")


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)


def _is_adapter(module: str) -> bool:
    return any(module == pkg or module.startswith(pkg + ".") for pkg in ADAPTER_PACKAGES)


def _from_targets(node: ast.ImportFrom) -> list[str]:
    """The modules a ``from ... import`` names, ``from dev_org import gateway`` included."""
    base = node.module or ""
    if node.level:  # the service sits in ``dev_org``, so one dot means ``dev_org``
        base = ".".join(filter(None, ["dev_org", base]))
    if base == "dev_org":
        return [f"dev_org.{alias.name}" for alias in node.names]
    return [base]


def _targets(node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    return _from_targets(node)


def adapter_imports(text: str) -> list[tuple[int, str]]:
    """Each ``(line, module)`` the source imports from an adapter package.

    The walk reaches every statement, so an import under ``if TYPE_CHECKING:``
    or inside a function counts as well: it still couples the service to the adapter.
    """
    nodes = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Import | ast.ImportFrom)]
    found = [(node.lineno, module) for node in nodes for module in _targets(node)]
    return sorted(item for item in found if _is_adapter(item[1]))


def gained(base: str, head: str, path: str = SERVICE) -> list[str]:
    """One line per adapter import ``head`` has beyond what ``base`` had, naming file, line and module."""
    allowed = Counter(module for _, module in adapter_imports(base))
    news: list[str] = []
    for line, module in adapter_imports(head):
        if allowed[module] > 0:
            allowed[module] -= 1
        else:
            news.append(f"{path}:{line}: imports the adapter module {module}")
    return news


def check(base: str, head: str, path: str = SERVICE) -> None:
    """Fail when ``head`` imports an adapter module more often than ``base`` did."""
    news = gained(base, head, path)
    intro = "the service gained an adapter import; ask for it through a contract instead:\n"
    assert not news, intro + "\n".join(news)


def base_of(root: pathlib.Path, mainline: tuple[str, ...] = MAINLINES) -> str | None:
    """The commit on main the branch started from, or None when none is known."""
    for ref in mainline:
        done = _git(root, "merge-base", "HEAD", ref)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    return None


def text_at(root: pathlib.Path, commit: str, path: str = SERVICE) -> str:
    """The file at ``path`` as it was at ``commit``, empty when it did not exist yet."""
    done = _git(root, "show", f"{commit}:{path}")
    return done.stdout if done.returncode == 0 else ""


def check_repo(root: pathlib.Path, mainline: tuple[str, ...] = MAINLINES) -> None:
    """Compare the checkout's service with the service at the merge-base with main."""
    base = base_of(root, mainline)
    if base is None:
        pytest.skip("no main to compare with: the checkout has no merge-base")
    check(text_at(root, base), (root / SERVICE).read_text(encoding="utf-8"))


# --- a seeded repository --------------------------------------------------

MAIN_SERVICE = "from dev_org.core import board\nfrom dev_org.gateway.clock import Clock\n"


def _commit(repo: pathlib.Path, text: str, message: str) -> None:
    path = repo / SERVICE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(repo, "add", SERVICE)
    assert _git(repo, "commit", "-q", "-m", message).returncode == 0


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git repository whose main holds a service with one adapter import."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _commit(repo, MAIN_SERVICE, "main")
    _git(repo, "checkout", "-q", "-b", "work")
    return repo


def test_a_new_adapter_import_in_the_service_fails(repo: pathlib.Path) -> None:
    added = "\nfrom dev_org.agents.session_store import opencode_session_store\n"
    _commit(repo, MAIN_SERVICE + added, "worse")
    with pytest.raises(AssertionError) as refused:
        check_repo(repo, ("main",))
    assert f"{SERVICE}:4: imports the adapter module dev_org.agents.session_store" in str(refused.value)
    assert "dev_org.gateway.clock" not in str(refused.value)


def test_each_adapter_package_and_import_form_is_counted() -> None:
    head = (
        "import dev_org.machines.runtime\n"
        "from dev_org import gateway\n"
        "from .agents import acp\n"
        "from dev_org import settings\n"
        "from dev_org.core import board\n"
    )
    assert adapter_imports(head) == [
        (1, "dev_org.machines.runtime"),
        (2, "dev_org.gateway"),
        (3, "dev_org.agents"),
    ]


def test_a_second_import_of_a_module_already_imported_counts(repo: pathlib.Path) -> None:
    _commit(repo, MAIN_SERVICE + "from dev_org.gateway.clock import SYSTEM\n", "again")
    with pytest.raises(AssertionError, match=r"py:3: imports the adapter module dev_org\.gateway\.clock"):
        check_repo(repo, ("main",))


def test_removing_an_adapter_import_lowers_the_bar(repo: pathlib.Path) -> None:
    _commit(repo, "from dev_org.core import board\n", "cleaner")
    check_repo(repo, ("main",))  # fewer adapter imports pass
    _git(repo, "checkout", "-q", "main")
    assert _git(repo, "merge", "-q", "--ff-only", "work").returncode == 0
    _git(repo, "checkout", "-q", "-b", "next")
    _commit(repo, "from dev_org.core import board\nfrom dev_org.gateway.clock import Clock\n", "back")
    with pytest.raises(AssertionError, match=r"dev_org\.gateway\.clock"):
        check_repo(repo, ("main",))  # the import main had before is now over the bar


def test_type_checking_imports_count_as_adapter_imports(repo: pathlib.Path) -> None:
    typed = MAIN_SERVICE + (
        "from typing import TYPE_CHECKING\n\n"
        "if TYPE_CHECKING:\n"
        "    from dev_org.gateway.github import GitHubAdapter\n"
    )
    assert (6, "dev_org.gateway.github") in adapter_imports(typed)
    _commit(repo, typed, "typed")
    with pytest.raises(AssertionError, match=r"py:6: imports the adapter module dev_org\.gateway\.github"):
        check_repo(repo, ("main",))


def test_the_service_has_no_more_adapter_imports_than_on_main() -> None:
    """The real ratchet: this checkout's service against the service at the merge-base with main."""
    check_repo(ROOT)
