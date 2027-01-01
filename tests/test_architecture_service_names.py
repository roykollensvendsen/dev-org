"""The service borrows only public names from other dev-org modules (issue #2915).

A leading underscore says a name is its module's own business. The service is
the shared layer every entry goes through, so a private name it imports ties
that module's inner workings to all of them. A module that has something the
service needs gives it a public name.
"""

from __future__ import annotations

import ast
import pathlib

SERVICE = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org" / "service" / "loop" / "service.py"
PACKAGE = "dev_org"


def _imported(node: ast.AST) -> list[str]:
    """The full dotted name of everything one import statement brings in."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        # The service sits at the top of the package, so a relative import starts there.
        parts = [PACKAGE] if node.level else []
        module = ".".join([*parts, *([node.module] if node.module else [])])
        return [f"{module}.{alias.name}" for alias in node.names]
    return []


def _is_private(name: str) -> bool:
    """Whether ``name`` is dev-org's own and any part of it starts with an underscore."""
    first, *rest = name.split(".")
    return first == PACKAGE and any(part.startswith("_") for part in rest)


def private_imports(path: pathlib.Path) -> list[str]:
    """Every underscored dev-org name the file at ``path`` imports, wherever the import stands."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sorted(name for node in ast.walk(tree) for name in _imported(node) if _is_private(name))


def test_the_service_imports_no_private_name_from_another_module() -> None:
    assert private_imports(SERVICE) == [], "give the name a public one in its own module"


def test_the_rule_catches_each_way_to_import_a_private_name(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "service.py"
    sample.write_text(
        "from dev_org.attempts.records import _load_attempts, issue_records\n"
        "from dev_org.follow.trace import _load_trace as load_trace\n"
        "from .steer import _gate\n"
        "import dev_org._hidden\n"
        "def later():\n"
        "    from dev_org.follow.watch import _durable_events\n",
        encoding="utf-8",
    )
    assert private_imports(sample) == [
        "dev_org._hidden",
        "dev_org.attempts.records._load_attempts",
        "dev_org.follow.trace._load_trace",
        "dev_org.follow.watch._durable_events",
        "dev_org.steer._gate",
    ]


def test_the_rule_spares_public_names_and_other_packages(tmp_path: pathlib.Path) -> None:
    sample = tmp_path / "service.py"
    sample.write_text(
        "from __future__ import annotations\n"
        "from _thread import _local\n"
        "from dev_org.attempts import run as _run\n"
        "from dev_org.settings import load_limits as _load_limits\n",
        encoding="utf-8",
    )
    assert private_imports(sample) == []
