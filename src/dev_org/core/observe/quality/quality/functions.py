"""The worst functions of a measurement: most paths, longest body and most arguments (issue #3303).

The Quality tab's Complexity view lists them together, as the approved demo
``docs/design/tui-demo/quality_demo.py`` does. Each list keeps the shape of
the demo's document: ``name``, ``file``, ``module``, ``cc``, ``body``,
``length``, ``args`` and ``flags``. A measure the adapter could not read is
``None``, never 0, and a function without its complexity is left out.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.contracts.adapter_contracts.language import FileFacts, FunctionFacts

#: How many functions each list keeps.
KEPT = 20
#: The document's lists, and the measure each is ordered on, largest first.
LISTS = (("worst_functions", "cc"), ("longest_functions", "body"), ("most_args", "args"))


def entry(module: str, path: str, func: FunctionFacts) -> dict[str, Any]:
    """One function as the document keeps it."""
    body = func.body_lines if func.body_lines is not None else func.lines
    return {
        "name": func.name,
        "file": path,
        "module": module,
        "cc": func.complexity,
        "body": body,
        "length": func.lines,
        "args": func.arguments,
        "flags": func.flag_arguments,
    }


def _all(read: dict[str, list[FileFacts]]) -> list[dict[str, Any]]:
    out = []
    for module, items in read.items():
        for facts in items:
            read_ones = [f for f in facts.functions or () if f.complexity is not None]
            out += [entry(module, str(facts.path), f) for f in read_ones]
    return out


def worst(read: dict[str, list[FileFacts]], kept: int = KEPT) -> dict[str, list[dict[str, Any]]]:
    """The ``kept`` most complex, longest and widest functions of the files read, largest first."""
    found = _all(read)
    return {name: sorted(found, key=_largest(on))[:kept] for name, on in LISTS}


def _largest(on: str) -> Callable[[dict[str, Any]], tuple[int, str, str]]:
    """The sort key putting the largest ``on`` first, then by file and name."""

    def key(func: dict[str, Any]) -> tuple[int, str, str]:
        return (-(func[on] or 0), str(func["file"]), str(func["name"]))

    return key
