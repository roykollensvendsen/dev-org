"""The delivery core never takes the whole record store (issue #3266, epic #2917).

``Store`` in ``dev_org.foundation.state`` is the contract for every kind of stored record.
The delivery core reads and writes its records through the callers it is given,
so no file in ``core/delivery`` may name that whole contract, in an import, a
module attribute, or a quoted type hint.
"""

from __future__ import annotations

import ast
import inspect
import pathlib
import re

from dev_org.core.delivery.steps import delivery
from dev_org.core.delivery.steps.delivery import DeliveryRunner

DELIVERY = pathlib.Path(delivery.__file__).parent
#: The whole contract, or one of the two stores that carry it out.
WHOLE_STORE = re.compile(r"\b(?:Store|InMemoryStore|PostgresStore)\b")


def _names_the_whole_store(node: ast.AST) -> bool:
    """Whether a node imports the whole store, reaches it through a module, or quotes it."""
    if isinstance(node, ast.ImportFrom):
        return any(WHOLE_STORE.fullmatch(alias.name) for alias in node.names)
    if isinstance(node, ast.Attribute):
        return WHOLE_STORE.fullmatch(node.attr) is not None
    if isinstance(node, ast.Name):
        return WHOLE_STORE.fullmatch(node.id) is not None
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and _quotes_store(node.value)


def _quotes_store(text: str) -> bool:
    """Whether a string reads as a type hint naming the whole store."""
    return len(text) < 200 and WHOLE_STORE.search(text) is not None and " " not in text.strip()


def _files_taking_the_whole_store(folder: pathlib.Path) -> list[str]:
    taking = []
    for path in sorted(folder.rglob("*.py")):
        if "tests" in path.relative_to(folder).parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(_names_the_whole_store(node) for node in ast.walk(tree)):
            taking.append(str(path.relative_to(folder)))
    return taking


def test_the_delivery_core_names_only_the_record_contracts_it_uses() -> None:
    assert (DELIVERY / "attempt.py").is_file()
    assert _files_taking_the_whole_store(DELIVERY) == []


def test_the_guard_sees_a_file_that_takes_the_whole_store_again(tmp_path: pathlib.Path) -> None:
    (tmp_path / "clean.py").write_text("from dev_org.state.store import TaskStore\n", encoding="utf-8")
    (tmp_path / "imports.py").write_text("from dev_org.state import Store\n", encoding="utf-8")
    (tmp_path / "attribute.py").write_text("def f(s: state.Store) -> None: ...\n", encoding="utf-8")
    (tmp_path / "quoted.py").write_text('def f(s: "state.store.Store") -> None: ...\n', encoding="utf-8")
    assert _files_taking_the_whole_store(tmp_path) == ["attribute.py", "imports.py", "quoted.py"]


def test_the_delivery_runner_is_built_without_a_store() -> None:
    hints = [str(p.annotation) for p in inspect.signature(DeliveryRunner.__init__).parameters.values()]
    assert not [hint for hint in hints if WHOLE_STORE.search(hint)]
