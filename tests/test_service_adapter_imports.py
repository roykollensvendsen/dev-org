"""The service may import no adapter at all (issue #4080, part of epic #3322).

Epic #3322 wants the core, the service included, to know no adapter. Issue
#4035 and issue #3692 removed the service's last imports from
``dev_org.adapters.agents``, so the bar is zero: any import of a module under
``dev_org.adapters.agents``, ``dev_org.adapters.gateway`` or the machines layer fails,
whatever main holds. This fixed refusal replaces the ratchet of issue #3825,
which only compared the service with the merge-base and so let a later branch
add an import back while no newer main had lowered the bar.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The guarded file, relative to the root.
SERVICE = "src/dev_org/service/loop/service.py"
#: The packages whose modules are adapters the service should not know.
ADAPTER_PACKAGES = (
    "dev_org.adapters.agents",
    "dev_org.adapters.gateway",
    "dev_org.adapters.machines",
    "dev_org.machines",
)
#: The package the guarded file sits in, which a relative import starts from.
SERVICE_PACKAGE = "dev_org.service.loop"


def _is_adapter(module: str) -> bool:
    return any(module == pkg or module.startswith(pkg + ".") for pkg in ADAPTER_PACKAGES)


def _from_targets(node: ast.ImportFrom) -> list[str]:
    """The modules a ``from ... import`` names, ``from dev_org.adapters import gateway`` included."""
    base = node.module or ""
    if node.level:  # one dot means the service's own package, each further dot one folder up
        package = SERVICE_PACKAGE.split(".")[: len(SERVICE_PACKAGE.split(".")) - node.level + 1]
        base = ".".join(filter(None, [*package, base]))
    if base in ("dev_org", "dev_org.adapters"):
        return [f"{base}.{alias.name}" for alias in node.names]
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


def check(text: str, path: str = SERVICE) -> None:
    """Fail when the source imports any adapter module, naming each line and module."""
    found = [f"{path}:{line}: imports the adapter module {module}" for line, module in adapter_imports(text)]
    intro = "the service may import no adapter; ask for it through a contract instead:\n"
    assert not found, intro + "\n".join(found)


def test_a_session_store_import_is_refused() -> None:
    text = "from dev_org.model.board import board\nfrom dev_org.adapters.agents.session_store import opencode_session_store\n"
    with pytest.raises(AssertionError) as refused:
        check(text)
    assert f"{SERVICE}:2: imports the adapter module dev_org.adapters.agents.session_store" in str(
        refused.value
    )


def test_contract_imports_are_allowed() -> None:
    check(
        "from dev_org.model.contracts.adapter_contracts import SessionStore\nimport dev_org.model.contracts.adapter_contracts\n"
    )


def test_each_adapter_package_and_import_form_is_counted() -> None:
    head = (
        "import dev_org.adapters.machines.runtime\n"
        "from dev_org.adapters import gateway\n"
        "from ...adapters.agents import acp\n"
        "from dev_org.service import settings\n"
        "from dev_org.model.board import board\n"
    )
    assert adapter_imports(head) == [
        (1, "dev_org.adapters.machines.runtime"),
        (2, "dev_org.adapters.gateway"),
        (3, "dev_org.adapters.agents"),
    ]


def test_type_checking_imports_are_refused() -> None:
    typed = (
        "from typing import TYPE_CHECKING\n\n"
        "if TYPE_CHECKING:\n"
        "    from dev_org.adapters.gateway.github import GitHubAdapter\n"
    )
    with pytest.raises(
        AssertionError, match=r"py:4: imports the adapter module dev_org\.adapters\.gateway\.github"
    ):
        check(typed)


def test_the_bar_is_zero_and_no_longer_read_from_main() -> None:
    """The ratchet of issue #3825 is gone: no mainline lookup, a docstring naming the zero bar."""
    for gone in ("MAINLINES", "base_of", "text_at", "check_repo"):
        assert gone not in globals()
    assert "the bar is zero" in (__doc__ or "")
    assert "issue #3825" in (__doc__ or "").replace("\n", " ")


def test_the_service_imports_no_adapter() -> None:
    """The real guard: this checkout's service, with a bar of zero whatever main holds."""
    check((ROOT / SERVICE).read_text(encoding="utf-8"))
