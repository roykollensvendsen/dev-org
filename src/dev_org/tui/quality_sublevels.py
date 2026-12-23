"""The page Enter opens on a layer of the Quality tab's grid: the layer's inner order (issue #3169).

It draws the ``dev-org.quality-sublevels.v1`` document that ``dev-org quality``
kept for the layer, with the same facts ``dev-org quality --sublevels LAYER``
prints: the sub-levels from the bottom up with their modules, then each import
that points up the module map's order, by file and line. It never measures.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from rich.text import Text
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

if TYPE_CHECKING:
    from textual.app import ComposeResult

#: What the page says when the kept document has no sub-levels for the layer.
NONE_KEPT = "No sub-levels kept for layer {layer} yet: run dev-org quality --record in a dev-org checkout."


def kept(doc: dict[str, Any], layer: str) -> dict[str, Any] | None:
    """The kept sub-level document of ``layer``, or None when the quality document has none."""
    found = (doc.get("sublevels") or {}).get(layer)
    return found if isinstance(found, dict) else None


def lines(found: dict[str, Any]) -> list[str]:
    """The layer's sub-levels from the bottom up, then each import that points up the map's order."""
    levels, up, unplaced = found["sublevels"], found["upward"], found["unplaced"]
    count = sum(len(modules) for modules in levels)
    out = [f"layer {found['layer']}: {count} modules in {len(levels)} sub-levels, from the bottom up"]
    out += [f"sub-level {i} ({len(names)}): {', '.join(names)}" for i, names in enumerate(levels)]
    out.append(f"imports that point up the module map's order: {len(up)}")
    out += [f"  {e['file']}:{e['line']} imports {e['to']}" for e in up]
    out.append(f"not checked, the module map's order does not name them: {len(unplaced)} of {count} modules")
    return out


def body(doc: dict[str, Any], layer: str) -> Text:
    """The page's text for ``layer``: its lines, an upward import in red, or why there are none."""
    found = kept(doc, layer)
    if found is None:
        return Text(NONE_KEPT.format(layer=layer), style="dim")
    text = Text()
    for line in lines(found):
        text.append(line + "\n", style="red" if line.startswith("  ") else "")
    return text


class SublevelPage(ModalScreen[None]):
    """The inner order of one layer, over the Quality tab."""

    DEFAULT_CSS = """
    SublevelPage { align: center middle; }
    SublevelPage > VerticalScroll { width: 90%; max-width: 140; height: 85%; border: round #0178d4;
                                    background: $panel; padding: 0 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,q", "close", "close")]

    def __init__(self, doc: dict[str, Any], layer: str) -> None:
        """Keep the quality document and the layer the page draws."""
        super().__init__()
        self.doc = doc
        self.shown_layer = layer

    def compose(self) -> ComposeResult:
        """A title, the layer's inner order, and how to close the page."""
        with VerticalScroll(id="sublevels"):
            yield Static(Text(f"Inside layer {self.shown_layer}", style="bold"))
            yield Static(body(self.doc, self.shown_layer), id="sublevels_body")
            yield Static(Text("↑↓ scroll · Esc closes", style="dim"))

    def on_mount(self) -> None:
        """The arrows scroll the page."""
        self.query_one("#sublevels").focus()

    def action_close(self) -> None:
        """Back to the grid."""
        self.dismiss(None)
