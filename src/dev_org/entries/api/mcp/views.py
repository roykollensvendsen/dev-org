"""Read views over MCP: one read-only tool and one resource per view (issue #779).

Every read view's command prints ``--json`` as one ``dev-org.view.v1``
document (P14, issue #777). An agent reads the same document over MCP instead
of running the command and parsing text (ADR-DEV-030). The tool runs the
view's own command in-process and returns what it prints, so the tool and the
command can never drift apart.

``VIEWS`` names each view of the schema's ``view`` list with its command, its
tool and its resource address. :class:`ViewWatch` remembers the views a client
subscribed to and tells which of them changed since the last look; the clock
field ``read_at`` alone is not a change.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.entries.api.mcp.registry import AccessLevel, Tool, ToolGroup

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class View:
    """One read view: the command that prints it, its tool and its resource."""

    name: str
    command: str
    takes_issue: bool = False

    @property
    def tool(self) -> str:
        """The read-only MCP tool that returns the view's document."""
        return f"view.{self.name}"

    @property
    def uri(self) -> str:
        """The resource address a client reads or subscribes to."""
        suffix = "/{issue}" if self.takes_issue else ""
        return f"devorg://view/{self.name}{suffix}"

    def argv(self, issue: int | None = None) -> list[str]:
        """The command line whose ``--json`` this view returns."""
        if self.takes_issue:
            if issue is None:
                msg = f"the {self.name} view needs an issue number"
                raise ValueError(msg)
            return [self.command, str(issue), "--json"]
        return [self.command, "--json"]


#: Every view of ``dev-org.view.v1``, keyed by its ``view`` name.
VIEWS: dict[str, View] = {
    view.name: view
    for view in (
        View("status", "status"),
        View("issue", "show", takes_issue=True),
        View("needs", "needs"),
        View("places", "places"),
        View("diagnose", "diagnose"),
        View("graph", "graph"),
        View("stats", "stats"),
    )
}


def _run_cli(argv: list[str]) -> str:
    """What the dev-org command prints on stdout, run in this process."""
    # The CLI is the composition edge: it is loaded only when a view is read.
    cli = importlib.import_module("dev_org.cli")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        cli.main(argv)
    return out.getvalue()


def read_view(
    name: str, issue: int | None = None, *, run: Callable[[list[str]], str] = _run_cli
) -> dict[str, object]:
    """The view's document, exactly as its command prints it with ``--json``."""
    view = VIEWS.get(name)
    if view is None:
        msg = f"no read view named {name!r}"
        raise KeyError(msg)
    document: dict[str, object] = json.loads(run(view.argv(issue)))
    return document


def views_group() -> ToolGroup:
    """The read-level tool group offering one read-only tool per view."""
    tools = tuple(
        Tool(view.tool, f"Return `dev-org {view.command} --json` as one dev-org.view.v1 document.")
        for view in VIEWS.values()
    )
    return ToolGroup(
        id="views",
        description="Read every dev-org view as the same JSON its command prints.",
        required_access=AccessLevel.READ,
        tools=tools,
    )


def _content(document: dict[str, object]) -> str:
    """The document without its clock, so a new read time alone is no change."""
    return json.dumps({k: v for k, v in document.items() if k != "read_at"}, sort_keys=True)


@dataclass
class ViewWatch:
    """The views a client subscribed to, and which of them changed since last look."""

    read: Callable[[str], dict[str, object]]
    _seen: dict[str, str | None] = field(default_factory=dict)

    @property
    def subscribed(self) -> tuple[str, ...]:
        """The resource addresses subscribed to, in subscription order."""
        return tuple(self._seen)

    def subscribe(self, uri: str) -> None:
        """Watch one view's resource; its first look is not a change."""
        self._seen.setdefault(uri, None)

    def unsubscribe(self, uri: str) -> None:
        """Stop watching one view's resource."""
        self._seen.pop(uri, None)

    def changed(self) -> list[str]:
        """Read every subscribed view once and name those whose content changed."""
        changed: list[str] = []
        for uri in list(self._seen):
            content = _content(self.read(uri))
            if self._seen[uri] is not None and self._seen[uri] != content:
                changed.append(uri)
            self._seen[uri] = content
        return changed


def view_of_uri(uri: str) -> tuple[str, int | None]:
    """The view name and issue number a resource address names."""
    parts = uri.removeprefix("devorg://view/").split("/")
    name = parts[0]
    if name not in VIEWS:
        msg = f"no read view at {uri!r}"
        raise KeyError(msg)
    return name, int(parts[1]) if len(parts) > 1 else None


__all__ = ["VIEWS", "View", "ViewWatch", "read_view", "view_of_uri", "views_group"]
