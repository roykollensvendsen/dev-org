"""The Rust language adapter of the quality measure (ADR-DEV-040, issue #3154).

It reads each ``.rs`` file into the same neutral facts the Python adapter
gives: the file's lines, every function with its length and cyclomatic
complexity (each ``if``, ``while``, ``for``, ``loop``, ``match`` arm, ``&&``,
``||`` and ``?`` adds one), every type with a ``trait`` counted abstract, and
each ``use crate::`` import inside the measured crate. It reads the text with
a small scanner, not a full parser, so comments and literals are blanked first.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.agents.protocol import ClassFacts, FileFacts, FunctionFacts

if TYPE_CHECKING:
    from pathlib import Path

_BLANKS = re.compile(
    r"//[^\n]*|/\*.*?\*/|r#*\"(?:.|\n)*?\"#*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\\n])'",
    re.DOTALL,
)
_FN = re.compile(r"\bfn\s+([A-Za-z_]\w*)")
_TYPE = re.compile(r"\b(struct|enum|union|trait)\s+([A-Za-z_]\w*)")
_USE = re.compile(r"\buse\s+crate::([^;]+);")
_BRANCH = re.compile(r"\b(?:if|while|for|loop)\b|=>|&&|\|\||\?")


def blank(text: str) -> str:
    """``text`` with comments and literals turned into spaces, newlines kept, so lines still count."""
    return _BLANKS.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def _closing(code: str, start: int, opening: str, closing: str) -> int:
    """The index of the bracket that closes the one at ``start``, or the end of ``code``."""
    depth = 0
    for i in range(start, len(code)):
        depth += (code[i] == opening) - (code[i] == closing)
        if depth == 0:
            return i
    return len(code) - 1


def _arguments(params: str) -> tuple[int, int]:
    parts = [p.strip() for p in re.sub(r"<[^<>]*>|\([^()]*\)", "", params).split(",")]
    parts = [p for p in parts if p and not re.fullmatch(r"&?\s*('\w+\s+)?(mut\s+)?self(\s*:.*)?", p)]
    return len(parts), sum(bool(re.search(r":\s*bool\s*$", p)) for p in parts)


def _line(code: str, index: int) -> int:
    return code.count("\n", 0, index) + 1


def _function(code: str, found: re.Match[str]) -> FunctionFacts | None:
    paren = code.find("(", found.end())
    if paren < 0:
        return None
    params_end = _closing(code, paren, "(", ")")
    brace, semi = code.find("{", params_end), code.find(";", params_end)
    if brace < 0 or 0 <= semi < brace:
        return None
    end = _closing(code, brace, "{", "}")
    body = code[brace + 1 : end]
    args, flags = _arguments(code[paren + 1 : params_end])
    first, last = _line(code, found.start()), _line(code, end)
    return FunctionFacts(
        name=found.group(1),
        lines=last - first + 1,
        body_lines=max(last - _line(code, brace) - 1, 1),
        complexity=1 + len(_BRANCH.findall(body)),
        arguments=args,
        flag_arguments=flags,
    )


def _use_names(path: str) -> list[str]:
    path = re.sub(r"\s+", "", path)
    head, brace, rest = path.partition("{")
    if not brace:
        return [path.replace("::", ".")]
    tails = [t for t in rest.rstrip("}").split(",") if t and t != "self"]
    prefix = head.rstrip(":").replace("::", ".")
    return [f"{prefix}.{t.replace('::', '.')}" for t in tails] or [prefix]


def facts(text: str, rel: Path) -> FileFacts:
    """The neutral facts of one Rust file's text."""
    code = blank(text)
    functions = (_function(code, m) for m in _FN.finditer(code))
    uses = [(name, _line(code, m.start())) for m in _USE.finditer(code) for name in _use_names(m.group(1))]
    return FileFacts(
        path=rel.as_posix(),
        lines=text.count("\n"),
        functions=tuple(f for f in functions if f is not None),
        classes=tuple(ClassFacts(m.group(2), m.group(1) == "trait") for m in _TYPE.finditer(code)),
        imports=tuple(name for name, _ in uses),
        import_lines=tuple(line for _, line in uses),
    )


class RustAdapter:
    """Reads a Rust crate's source folder; each import is named from the crate root."""

    name = "rust"

    def files(self, root: Path) -> list[Path]:
        """Every Rust file under ``root``, test folders and build output left out."""
        skip = {"tests", "target", "benches"}
        return sorted(p for p in root.rglob("*.rs") if not skip & set(p.relative_to(root).parts))

    def read(self, root: Path, path: Path) -> FileFacts:
        """The facts of one Rust file under ``root``."""
        return facts(path.read_text(encoding="utf-8"), path.relative_to(root))
