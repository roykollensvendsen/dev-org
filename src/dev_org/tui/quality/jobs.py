"""The Quality tab's Responsibility view: each module's extra jobs, worst first (issue #1701).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Responsibility view
(TUI-16): the groups by imports, by changes and inside one file, the
sentence the module writes its job in with an "and" marked, and Enter
folding a module out into its groups, coloured by sign.
"""

from __future__ import annotations

from typing import Any, Literal

from rich.text import Text

VIEW = "Responsibility"
#: The columns, left to right: header and width.
COLUMNS = (
    ("module", 26),
    ("layer", 11),
    ("lines", 7),
    ("extra", 6),
    ("jobs", 5),
    ("reasons", 8),
    ("in file", 8),
    ("says job", 9),
    ("its job, as written", 60),
)
#: The columns of names, left-aligned; then the numbers, then the words.
NAME_COLUMNS, NUMBER_COLUMNS = 2, 7
#: How long a group's file list or the job sentence is drawn.
WORDS = 60
#: Each sign's colour when a module is folded out.
IMPORTS, CHANGES, IN_FILE = "cyan", "magenta", "yellow"
#: An unmeasured or zero count, drawn as the demo's dash.
NONE = "\N{EN DASH}"


def header(index: int) -> Text:
    """A column's header; the view is sorted on 'extra', so that one is marked."""
    label, _ = COLUMNS[index]
    justify: Literal["left", "right"] = "right" if NAME_COLUMNS <= index < NUMBER_COLUMNS else "left"
    if label == "extra":
        return Text("▼" + label, style="bold #0178d4", justify=justify)
    return Text(label, justify=justify)


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width."""
    return [(header(i), width) for i, (_, width) in enumerate(COLUMNS)]


def _count(value: int | None, bad: int) -> Text:
    """A count, bold red when it is over what one job would show, a dim dash when none."""
    number = value or 0
    return Text(str(number) if number else NONE, style="bold red" if number > bad else "dim", justify="right")


def measured(m: dict[str, Any]) -> bool:
    """Whether the module's jobs were counted at all; the Rust adapter counts none (issue #3305)."""
    return any(m.get(key) is not None for key in ("jobs", "extra_jobs", "stated"))


def says(m: dict[str, Any]) -> Text:
    """● the job is written down plainly, ◐ written with an 'and', a dash when not written down."""
    if not m.get("stated"):
        return Text(NONE, style="yellow")
    if m.get("mixed_words"):
        return Text("◐", style="yellow")
    return Text("●", style="green")


def sentence(m: dict[str, Any]) -> Text:
    """The sentence the module writes its job in, each joining word in it marked."""
    said = str(m.get("sentence") or "")[:WORDS]
    missing = "not written down" if measured(m) else "not measured"
    words = Text(said or missing, style="" if said else "dim")
    for word in m.get("mixed_words") or []:
        words.highlight_regex(rf"\b{word}\b", "bold yellow")
    return words


def cells(m: dict[str, Any], *, is_open: bool = False) -> list[Text]:
    """One module's row, with ▸ when it is folded in and ▾ when folded out."""
    name = Text.assemble(("▾ " if is_open else "▸ ", "dim"), str(m["module"])[:24])
    return [
        name,
        Text(str(m.get("layer", ""))),
        Text(f"{m.get('lines', 0):,}", justify="right"),
        _count(m.get("extra_jobs"), 0),
        _count(m.get("parts"), 1),
        _count(m.get("reasons"), 1),
        _count(m.get("file_jobs"), 1),
        says(m),
        sentence(m),
    ]


def _group(label: str, colour: str, words: str, lines: str = "") -> list[Text]:
    blank = [Text("")] * (len(COLUMNS) - 4)
    return [
        Text(f"   {label}", style=colour),
        Text(""),
        Text(lines, justify="right"),
        *blank,
        Text(words[:WORDS]),
    ]


def groups(m: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """A module folded out: its groups by imports, by changes and inside its large files."""
    key = str(m["module"])
    out = [
        (f"{key}/p{i}", _group(f"imports {i + 1}", IMPORTS, ", ".join(files)))
        for i, files in enumerate(m.get("part_files") or [])
    ]
    out += [
        (f"{key}/r{i}", _group(f"changes {i + 1}", CHANGES, ", ".join(f.rsplit("/", 1)[-1] for f in files)))
        for i, files in enumerate(m.get("reason_files") or [])
    ]
    for big in m.get("big_files") or []:
        name = str(big["file"]).rsplit("/", 1)[-1][:14]
        out += [
            (
                f"{key}/f{big['file']}{i}",
                _group(f"{name} {i + 1}", IN_FILE, ", ".join(g["names"]), f"{g['lines']:,}"),
            )
            for i, g in enumerate(big.get("job_groups") or [])
        ]
    return out


def rows(doc: dict[str, Any], open_mods: frozenset[str] = frozenset()) -> list[tuple[str, list[Text]]]:
    """Every module, most extra jobs first and the larger first among equals; open ones folded out."""
    mods = sorted(doc.get("modules", []), key=lambda m: (-(m.get("extra_jobs") or 0), -m.get("lines", 0)))
    out: list[tuple[str, list[Text]]] = []
    for m in mods:
        is_open = m["module"] in open_mods
        out.append((str(m["module"]), cells(m, is_open=is_open)))
        if is_open:
            out += groups(m)
    return out


def title(doc: dict[str, Any]) -> str:
    """The view's title: the system's extra jobs and in how many modules."""
    s = doc.get("system", {})
    if doc.get("modules") and not any(measured(m) for m in doc["modules"]):
        return "Jobs per module: not measured for this project"
    extra, spread = s.get("extra_jobs", 0), s.get("modules_with_extra", 0)
    return f"Jobs per module: {extra} extra jobs in {spread} modules, worst first"


def fold(open_mods: frozenset[str], key: str) -> frozenset[str]:
    """Enter on a module, or on one of its groups, folds that module out or in."""
    module = key.split("/", maxsplit=1)[0]
    return open_mods ^ {module} if module else open_mods
