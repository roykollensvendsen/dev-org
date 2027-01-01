"""The checks of a generation's record live apart from its printing (issue #2902)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.foundation.state.generation_record import check
from dev_org.foundation.state.generation_record import check as record_check
from dev_org.foundation.state.generation_record import text as record

#: What the checking file defines and the printing file still offers.
SHARED = ("SCHEMA", "VERDICTS", "RecordError", "validate", "as_dict", "as_list", "as_int")


def _imported(source: str) -> set[str]:
    """Every module a source file names in an import, with the names taken from it."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            names.add(module)
            names.update(f"{module}.{alias.name}" for alias in node.names)
    return names


def test_the_record_checks_live_in_their_own_file() -> None:
    assert record_check.validate.__module__ == "dev_org.foundation.state.generation_record.check"
    assert record_check.RecordError.__module__ == "dev_org.foundation.state.generation_record.check"
    different = [name for name in SHARED if getattr(record, name) is not getattr(record_check, name)]
    assert different == []
    assert [name for name in SHARED if getattr(check, name) is not getattr(record_check, name)] == []
    imported = _imported(pathlib.Path(check.__file__).read_text(encoding="utf-8"))
    assert [name for name in imported if name.startswith((".", "dev_org"))] == []
