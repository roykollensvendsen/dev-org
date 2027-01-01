"""Wire the idle lane's refill into ``dev-org work`` (issue #1531).

The loop's selection is wrapped: on every pick the refill step sees the same
board and tops up the ready stock when it is short (issue #1544). The step
itself, on the engine and the GitHub board, is built in the loop wiring
(issue #3720); this command only hands it the module map, the hotspots
and the project's specification.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality import quality_door as quality
from dev_org.entries.commands.modules import graph_lines, modules_root, read_modules
from dev_org.entries.commands.quality import documents_of
from dev_org.model.backlog.refill_hotspots import Hotspot
from dev_org.model.board.board_files import lane_files

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.board.board import BoardIssue

MODULE_MAP = Path("docs/design/module-map.md")
#: Where a project's specification lives: the folder the start-project skill
#: writes, and the page of system rules dev-org's own repository also has.
SPEC_FOLDER = Path("spec")
SPEC_PAGE = Path("dev-org-specification.md")


def refilling(
    select: Callable[..., BoardIssue | None],
    step: Callable[[list[BoardIssue], list[str]], object],
) -> Callable[..., BoardIssue | None]:
    """The loop's selection, letting the refill look at the same board on every pick.

    Issue #1544: the refill ran only when the select picked nothing, but the
    stock should be topped up whenever fewer than twice the lanes are free.
    The step itself checks that count and keeps its own pause between drafts.
    """

    def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
        chosen = select(issues, **kwargs)
        running = kwargs.get("running_files", ())
        groups = list(running) if isinstance(running, list | tuple) else []
        if chosen is not None:
            groups.append(lane_files(chosen))  # the pick is about to run, so it is no longer free
        step(issues, sorted({name for group in groups for name in group}))
        return chosen

    return _select


def in_background(
    step: Callable[[list[BoardIssue], list[str]], object],
) -> Callable[[list[BoardIssue], list[str]], None]:
    """Run the refill beside the loop, one at a time (issue #2542).

    A draft asks an engine and can take minutes, and the pick waited for it.
    A pick made while a refill still runs leaves it alone. The thread is not
    a daemon, so a single pass still files its draft before the program ends.
    """
    busy = threading.Lock()

    def _run(issues: list[BoardIssue], files: list[str]) -> None:
        try:
            step(issues, files)
        finally:
            busy.release()

    def _start(issues: list[BoardIssue], files: list[str]) -> None:
        if busy.acquire(blocking=False):
            threading.Thread(target=_run, args=(list(issues), files), name="dev-org-refill").start()

    return _start


def module_map_text() -> str:
    """The module list the refill step is handed: the design note, or the declared modules' lines.

    A checkout with the design note is shown it, exactly as before. One without
    the note but with declared modules is shown the graph ``dev-org modules``
    prints; with neither, one sentence says no module list exists and the drafting
    still runs (issue #4609).
    """
    if MODULE_MAP.exists():
        return MODULE_MAP.read_text(encoding="utf-8")
    found = read_modules(modules_root(Path.cwd()))
    if found:
        return "\n".join(graph_lines(found))
    return "This project declares no module list, so the engine must guess where code belongs."


def specification_text() -> str:
    """The checkout's specification, every page of it, or an empty string when it has none (issue #4523)."""
    pages = [*sorted(SPEC_FOLDER.rglob("*.md")), *([SPEC_PAGE] if SPEC_PAGE.exists() else [])]
    return "\n\n".join(page.read_text(encoding="utf-8") for page in pages)


def hotspots_of(doc: dict[str, Any] | None) -> list[Hotspot]:
    """The kept quality document's hotspot list, worst first, as the refill reads it (issue #2343)."""
    if not doc:
        return []
    rows = {str(row["module"]): row for row in doc.get("modules", [])}
    changes = {name: int(row.get("changes") or 0) for name, row in rows.items()}
    ranked = quality.hotspots(doc, changes, doc.get("deliveries") or {})
    root = quality.source_root(doc)
    check = quality.check_command(doc)
    return [
        Hotspot(str(h["module"]), quality.complex_functions(rows[h["module"]], root), check) for h in ranked
    ]


def kept_hotspots() -> list[Hotspot]:
    """The hotspots of the newest kept quality document, which the refill step is handed."""
    return hotspots_of(quality.latest_document(Path.cwd(), documents_of(Path.cwd())))
