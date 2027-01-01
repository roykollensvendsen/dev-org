"""The source files no entry file reaches by its imports (issue #5703, GEN-R42).

Starting from the profile's entry files (the command line's and the voice
plug-in's for dev-org), every file an import names is reached, and so is each
package an imported file sits in, as Python runs those on import. An import
inside a function counts; one made only for type checking does not, because
the language adapter leaves it out of ``imports``. A module loaded by a literal
name at run time (``dynamic_imports``) counts too. Test files are never counted.

The count is a warning only: it has no grade and the ratchet does not hold it.
It is ``None`` when a file's imports could not be read or no entry file exists.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.contracts.adapter_contracts.language import FileFacts

#: The quality document's field that lists the unreached files and their count.
FIELD = "unreached"


def _dotted(path: str) -> str:
    """The dotted module name of a file relative to the root: ``a/b/__init__.py`` is ``a.b``."""
    parts = path.removesuffix(".py").split("/")
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _is_test(path: str) -> bool:
    parts = path.split("/")
    return "tests" in parts[:-1] or parts[-1] == "conftest.py"


def _prefixes(name: str) -> list[str]:
    """``a.b.c`` and every package above it, the root package (``""``) included."""
    parts = name.split(".") if name else []
    return ["", *(".".join(parts[: n + 1]) for n in range(len(parts)))]


def _walk(by_name: dict[str, FileFacts], start: Iterable[str]) -> set[str]:
    """The dotted names of every file reached from ``start`` by imports."""
    seen: set[str] = set()
    todo = list(start)
    while todo:
        name = todo.pop()
        if name in seen or name not in by_name:
            continue
        seen.add(name)
        todo += [*_prefixes(name), *(p for imported in _names(by_name[name]) for p in _prefixes(imported))]
    return seen


def _names(facts: FileFacts) -> tuple[str, ...]:
    """What one file imports, those it loads by a literal name at run time included."""
    return (*(facts.imports or ()), *(facts.dynamic_imports or ()))


def _sources(files: Iterable[FileFacts]) -> dict[str, FileFacts] | None:
    """Each source file by its dotted name, tests left out; None when one file's imports are unread."""
    source = [f for f in files if not _is_test(f.path)]
    if any(f.imports is None for f in source):
        return None
    return {_dotted(f.path): f for f in source}


def unreached(files: Iterable[FileFacts], entries: Iterable[str]) -> dict[str, Any] | None:
    """The source files no entry reaches and their number; None when the imports were not measured."""
    by_name = _sources(files)
    start = [_dotted(e) for e in entries if _dotted(e) in (by_name or {})]
    if by_name is None or not start:
        return None
    seen = _walk(by_name, start)
    left = sorted(f.path for name, f in by_name.items() if name not in seen)
    return {"count": len(left), "files": left}
