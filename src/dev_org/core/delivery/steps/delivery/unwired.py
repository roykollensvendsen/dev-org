"""A delivery that says its feature is not wired in files the follow-up (issue #1454).

Twice on 17 December a delivery built a feature, said in its own report that
nothing called it yet, and closed its issue on merge; the supervisor had to
notice the sentence and file the follow-up by hand. Dev-org now reads the
engine's report for such a sentence, files one "Wire in: <title>" issue with
the parent's criteria, and the pull request then keeps the parent open.
"""

from __future__ import annotations

import ast
import pathlib
import re
import tomllib
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.model.board.issue_line import last_lines

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
    from dev_org.model.board.lifecycle import AttemptOutcome

#: The trace event a filed follow-up writes.
UNWIRED_EVENT = "delivery.unwired_followup"

#: A sentence saying the change is built but not yet called in the real flow.
_UNWIRED = re.compile(
    r"\b(?:not|never|isn't|is\s+not)\s+(?:yet\s+)?(?:called|wired|connected|hooked\s+up|invoked)\b"
    r"|\bunwired\b|\bnothing\s+(?:yet\s+)?calls\b|\bno\s+caller\b",
    re.IGNORECASE,
)


@runtime_checkable
class IssueFiler(Protocol):
    """The one gateway call the follow-up needs: create an issue."""

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue and return its number."""
        ...


def unwired_sentences(report: EngineReport | None) -> tuple[str, ...]:
    """The report's sentences that say the change is not yet called, wired or connected."""
    if report is None:
        return ()
    lines = (*report.weak_points, *report.changed, *report.intent)
    return tuple(line for line in lines if _UNWIRED.search(line))


def followup_title(title: str) -> str:
    """The follow-up's title: ``Wire in: <parent title>``."""
    return f"Wire in: {title.strip()}"


def followup_body(*, number: str, sentences: Sequence[str], criteria: Sequence[str]) -> str:
    """The follow-up's body in the slice template's shape, with the parent's criteria."""
    said = [f"> {sentence}" for sentence in sentences]
    wanted = [
        f"- [ ] {n}. {text} In the real flow, not only in a test." for n, text in enumerate(criteria, 1)
    ]
    if not wanted:
        wanted = ["- [ ] 1. The feature of the parent issue runs in the real flow."]
    return "\n".join(
        [
            "## Why",
            "",
            f"The delivery of issue #{number} built its feature, but its report or diff shows it is unwired:",
            "",
            *said,
            "",
            "A feature nothing calls does nothing for the owner.",
            f"Issue #{number} stays open until this merges.",
            "",
            "## Acceptance criteria",
            "",
            *wanted,
            "",
            "## Depends on",
            "",
            "- nothing",
        ]
    )


def file_unwired_followup(
    gateway: object,
    *,
    external_id: str,
    title: str,
    report: EngineReport | tuple[EngineReport | None, Sequence[str]] | None,
    outcome: AttemptOutcome,
) -> tuple[str, dict[str, object]] | None:
    """File the follow-up when a complete delivery says, or shows, it is not wired in.

    ``report`` is the engine's report, or that report paired with sentences
    dev-org wrote itself from the diff, such as a new module nothing imports
    (issue #1532). Returns the follow-up's number and the
    ``delivery.unwired_followup`` record for the caller to write, or None
    when nothing was filed: neither the report nor the diff shows an
    unwired feature, the delivery is a draft that keeps its issue open
    anyway, or the gateway cannot create issues.
    """
    engine, found = report if isinstance(report, tuple) else (report, ())
    sentences = (*unwired_sentences(engine), *found)
    if not sentences or not outcome.complete or not isinstance(gateway, IssueFiler):
        return None
    number = external_id.removeprefix("GH-").removeprefix("#")
    criteria = [item.text for item in outcome.evidence]
    followup = str(
        gateway.create_issue(
            title=followup_title(title),
            body=followup_body(number=number, sentences=sentences, criteria=criteria),
            labels=(),
            milestone=None,
        )
    ).removeprefix("#")
    record: dict[str, object] = {
        "event_type": UNWIRED_EVENT,
        "external_id": external_id,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"issue": external_id, "followup": followup, "sentences": list(sentences)},
    }
    return followup, record


def _dotted(path: str) -> str | None:
    """The dotted name of a source file under ``src/``, or None for anything else."""
    if not path.startswith("src/dev_org/") or not path.endswith(".py"):
        return None
    parts = pathlib.PurePosixPath(path).parts
    names = [*parts[1:-1], parts[-1].removesuffix(".py")]
    return ".".join(names[:-1] if names[-1] == "__init__" else names)


def _is_test(path: pathlib.PurePath) -> bool:
    """Whether a source file is a test, which never counts as wiring a module in."""
    return path.name.startswith("test_") or "tests" in path.parts or path.name == "conftest.py"


def _from_base(node: ast.ImportFrom, package: str) -> str:
    """The module a ``from ... import`` names, with a relative one resolved against ``package``."""
    base = node.module or ""
    if not node.level:
        return base
    parts = package.split(".")
    anchor = parts[: max(len(parts) - node.level + 1, 0)]
    return ".".join([*anchor, *([base] if base else [])])


def _names_of(node: ast.AST, package: str) -> set[str]:
    """The module names one syntax node imports, or an empty set when it imports none."""
    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}
    if isinstance(node, ast.ImportFrom):
        base = _from_base(node, package)
        return {base, *(f"{base}.{alias.name}" for alias in node.names)}
    if isinstance(node, ast.Constant) and str(node.value).startswith("dev_org."):
        return {str(node.value)}  # importlib.import_module("dev_org.x")
    return set()


def _imported_names(tree: ast.AST, package: str) -> set[str]:
    """Every module name a file imports, at load or inside a function, with relative names resolved."""
    found: set[str] = set()
    for node in ast.walk(tree):
        found |= _names_of(node, package)
    return found


def _provided(root: pathlib.Path) -> set[str]:
    """The module names every ``module.toml`` under ``src/dev_org`` lists as provided."""
    names: set[str] = set()
    for toml in (root / "src" / "dev_org").rglob("module.toml"):
        try:
            data = tomllib.loads(toml.read_text(encoding="utf-8"))
        except OSError, tomllib.TOMLDecodeError:
            continue
        for item in data.get("module", {}).get("provides", []):
            names.update(str(name) for name in item.get("names", []))
    return names


def unimported_modules(
    root: pathlib.Path, added: Iterable[str], expected: Iterable[str] = ()
) -> tuple[str, ...]:
    """The added modules under ``src/dev_org`` that no non-test source module imports (issue #1532).

    ``root`` is the delivery's working tree, ``added`` the paths the branch
    adds, ``expected`` the issue's expected files. An added module the
    expected files name as an entry point (a command under
    ``src/dev_org/entries/commands/``, or one a ``module.toml`` provides) is not reported.
    """
    candidates = _new_modules(added)
    if not candidates:
        return ()
    named = {name.strip() for name in expected}
    return _left_over(candidates, _imported_by_sources(root), _provided(root), named)


def _new_modules(added: Iterable[str]) -> dict[str, str]:
    """Step one: the added non-test source files under ``src/dev_org``, by path, with their dotted names."""
    found: dict[str, str] = {}
    for path in added:
        name = _dotted(path)
        if name and not _is_test(pathlib.PurePosixPath(path)):
            found[path] = name
    return found


def _file_imports(root: pathlib.Path, source: pathlib.Path) -> set[str]:
    """The module names one non-test source file imports, less its own; none for a test or bad file."""
    if _is_test(source.relative_to(root)):
        return set()
    try:
        tree = ast.parse(source.read_text(encoding="utf-8"))
    except OSError, SyntaxError, ValueError:
        return set()
    own = _dotted(source.relative_to(root).as_posix()) or ""
    package = own if source.name == "__init__.py" else own.rpartition(".")[0]
    return _imported_names(tree, package) - {own}


def _imported_by_sources(root: pathlib.Path) -> set[str]:
    """Step two: every module name a non-test source module imports, with the packages that loads."""
    imported: set[str] = set()
    for source in (root / "src" / "dev_org").rglob("*.py"):
        imported |= _file_imports(root, source)
    # Importing ``a.b.c`` loads the packages ``a.b`` and ``a`` too.
    return imported | {
        name.rsplit(".", depth)[0] for name in imported for depth in range(1, name.count(".") + 1)
    }


def _left_over(
    candidates: dict[str, str], imported: set[str], provided: set[str], named: set[str]
) -> tuple[str, ...]:
    """Step three: the new modules nothing imports, less an entry point the expected files name."""
    unwired = []
    for path, name in sorted(candidates.items()):
        entry = path.startswith("src/dev_org/entries/commands/") or name in provided
        if name in imported or (entry and path in named):
            continue
        unwired.append(path)
    return tuple(unwired)


def unimported_sentences(paths: Iterable[str]) -> tuple[str, ...]:
    """One sentence per added module nothing imports, in the words the follow-up quotes."""
    said = "is not imported by any other source module, so nothing calls it."
    return tuple(f"The new module {path} {said}" for path in paths)


def wired_in_line(*, number: str, followup: str) -> str:
    """The last lines of a body whose feature is not yet wired in: the parent stays open."""
    why = (
        f"The feature is built but not yet called in the real flow. Issue #{followup} wires it in, "
        "and this issue stays open until it merges."
    )
    return last_lines(number, why)


__all__ = [
    "UNWIRED_EVENT",
    "IssueFiler",
    "file_unwired_followup",
    "followup_body",
    "followup_title",
    "unimported_modules",
    "unimported_sentences",
    "unwired_sentences",
    "wired_in_line",
]
