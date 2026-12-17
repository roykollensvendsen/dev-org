"""One line naming each key and what it does, drawn as a single widget (issue #1356).

Textual's own footer builds a widget per key and restyles each one whenever
the focus or the screen changes, which took most of a key's 0.4 to 1.5 s on a
big trace. This bar writes the same words into one line of text instead.
"""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

KEY = "bold #e3b341"
DOES = "#8b949e"


class KeyBar(Static):
    """The key bar: each shown key with what it does, and each group's keys with the group's name."""

    DEFAULT_CSS = "KeyBar { dock: bottom; height: 1; background: #161b22; }"

    def on_mount(self) -> None:
        """Draw again whenever the keys in force change, as Textual's footer does."""
        self.screen.bindings_updated_signal.subscribe(self, self.redraw)
        self.call_after_refresh(self.redraw)

    def redraw(self, _screen: object = None) -> None:
        """Update the line only when its words changed."""
        line = self.line()
        if line.plain != getattr(self, "_plain", None):
            self._plain = line.plain
            self.update(line)

    def line(self) -> Text:
        """Ungrouped keys in turn, then each group's keys and its name once."""
        entries: dict[str, tuple[list[str], str]] = {}
        actions: set[str] = set()
        for _node, binding, enabled, _tip in self.screen.active_bindings.values():
            if not binding.show or not enabled:
                continue
            key = self.app.get_key_display(binding)
            if binding.action in actions:  # one key per action, as Textual's footer shows
                continue
            actions.add(binding.action)
            if binding.group is None:
                entries[f"key:{binding.key}"] = ([key], binding.description)
            else:
                name = binding.group.description
                entries.setdefault(f"group:{name}", ([], name))[0].append(key)
        # Help and quit always show, at the end; on a narrow screen the other
        # keys that do not fit give way to them (issue #1389).
        pinned = [e for k, e in entries.items() if k in PINNED]
        room = (self.size.width or 10**6) - sum(_width(e) for e in pinned)
        shown = []
        for k, e in entries.items():
            if k not in PINNED and _width(e) <= room:
                shown.append(e)
                room -= _width(e)
        t = Text(no_wrap=True, overflow="ellipsis")
        for keys, does in shown + pinned:
            t.append(" " + " ".join(keys), style=KEY)
            t.append(f" {does} ", style=DOES)
        return t

    def on_resize(self) -> None:
        """A new width may fit more keys, or fewer."""
        self.redraw()


PINNED = ("key:question_mark", "key:q")


def _width(entry: tuple[list[str], str]) -> int:
    """How many columns one key's entry takes on the bar."""
    keys, does = entry
    return Text(" " + " ".join(keys) + f" {does} ").cell_len
