"""The functions of a Rust source text, for the quality measure's Rust adapter (ADR-DEV-040, issue #3207).

It reads the text without a Rust parser: strings, chars and comments are
blanked first, so a brace inside them never ends a function. Each ``fn`` with
a body, methods of ``impl`` and ``trait`` blocks included, gives one
:class:`FunctionFacts`. A trait method without a body is left out. A text it
cannot read (an unclosed string or comment, unbalanced braces) gives ``None``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from dev_org.model.contracts.adapter_contracts.language import FunctionFacts

_OPENER = re.compile(r"//|/\*|(?<!\w)b?r#*\"|(?<!\w)b?\"|\"|'")
_STRING_REST = re.compile(r'(?:\\.|[^"\\])*"', re.DOTALL)
_CHAR_REST = re.compile(r"(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]{1,6}\}|.)|[^\\'\n])'")
_BLOCK = re.compile(r"/\*|\*/")
_NOT_NEWLINE = re.compile(r"[^\n]")
_SPACE = re.compile(r"\s*")
_FN = re.compile(r"(?<!\w)fn\s+(?:r#)?([A-Za-z_]\w*)")
_BODY = re.compile(r"[{;\[\]]")
_BRANCH = re.compile(r"(?<!\w)(?:if|while|for|loop)(?!\w)|&&|\|\||\?")
_MATCH = re.compile(r"(?<!\w)match(?!\w)")
_ARM_TOKENS = re.compile(r"=>|[{}()\[\]]")
_SELF = re.compile(r"^(?:&\s*(?:'\w+\s+)?)?(?:mut\s+)?self(?!\w)")
_TYPE_COLON = re.compile(r"(?<!:):(?!:)")


class _UnreadableError(Exception):
    """The text is not Rust this reader can follow."""


@dataclass(frozen=True)
class _Span:
    name: str
    start: int
    params: str
    open: int
    close: int


def _blank(span: str) -> str:
    return _NOT_NEWLINE.sub(" ", span)


def _block_end(text: str, start: int) -> int | None:
    depth = 0
    for found in _BLOCK.finditer(text, start):
        depth += 1 if found.group() == "/*" else -1
        if depth == 0:
            return found.end()
    return None


def _quoted_end(text: str, start: int, opener: str) -> int | None:
    if "r" in opener:
        closer = '"' + "#" * opener.count("#")
        end = text.find(closer, start + len(opener))
        return None if end < 0 else end + len(closer)
    found = _STRING_REST.match(text, start + len(opener))
    return found.end() if found else None


def _end(text: str, start: int, opener: str) -> int | None:
    if opener == "//":
        end = text.find("\n", start)
        return len(text) if end < 0 else end
    if opener == "/*":
        return _block_end(text, start)
    if opener == "'":
        found = _CHAR_REST.match(text, start + 1)
        return found.end() if found else start + 1
    return _quoted_end(text, start, opener)


def mask(text: str) -> str | None:
    """The text with every string, char and comment blanked, lines kept; None when one never closes.

    It is the Rust adapter's one way to blank a text: the imports and the types read it too.
    """
    out: list[str] = []
    pos = 0
    while found := _OPENER.search(text, pos):
        end = _end(text, found.start(), found.group())
        if end is None:
            return None
        span = text[found.start() : end]
        out += [text[pos : found.start()], span if span == "'" else _blank(span)]
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _pairs(text: str, opener: str, closer: str) -> dict[int, int]:
    stack: list[int] = []
    pairs: dict[int, int] = {}
    for i, ch in enumerate(text):
        if ch == opener:
            stack.append(i)
        elif ch == closer:
            if not stack:
                raise _UnreadableError
            pairs[stack.pop()] = i
    if stack:
        raise _UnreadableError
    return pairs


def _depth_step(text: str, i: int) -> int:
    ch = text[i]
    if ch in "([{<":
        return 1
    if ch in ")]}" or (ch == ">" and text[i - 1 : i] != "-"):
        return -1
    return 0


def _skip_space(text: str, pos: int) -> int:
    found = _SPACE.match(text, pos)
    return found.end() if found else pos


def _skip_generics(text: str, pos: int) -> int:
    pos = _skip_space(text, pos)
    if not text.startswith("<", pos):
        return pos
    depth = 0
    for i in range(pos, len(text)):
        depth += _depth_step(text, i)
        if depth == 0:
            return _skip_space(text, i + 1)
    raise _UnreadableError


def _body_start(text: str, pos: int) -> int:
    depth = 0
    for found in _BODY.finditer(text, pos):
        ch = found.group()
        if ch in "[]":
            depth += 1 if ch == "[" else -1
        elif depth == 0:
            return found.start()
    raise _UnreadableError


def _span(text: str, found: re.Match[str], braces: dict[int, int], parens: dict[int, int]) -> _Span | None:
    open_paren = _skip_generics(text, found.end())
    if open_paren not in parens:
        raise _UnreadableError
    close_paren = parens[open_paren]
    body = _body_start(text, close_paren)
    if text[body] == ";":
        return None
    return _Span(found.group(1), found.start(), text[open_paren + 1 : close_paren], body, braces[body])


def _spans(text: str) -> list[_Span]:
    braces, parens = _pairs(text, "{", "}"), _pairs(text, "(", ")")
    found = (_span(text, f, braces, parens) for f in _FN.finditer(text))
    return [s for s in found if s is not None]


def _arms(body: str, open_: int, close: int) -> int:
    depth = 0
    arms = 0
    for token in _ARM_TOKENS.finditer(body, open_, close + 1):
        if token.group() == "=>":
            arms += depth == 1
        else:
            depth += 1 if token.group() in "{([" else -1
    return arms


def _match_arms(body: str) -> int:
    pairs = _pairs(body, "{", "}")
    extra = 0
    for found in _MATCH.finditer(body):
        open_ = body.find("{", found.end())
        if open_ in pairs:
            extra += _arms(body, open_, pairs[open_])
    return extra


def complexity(body: str) -> int:
    """1, plus each ``if``, ``while``, ``for``, ``loop``, ``&&``, ``||``, ``?`` and match arm."""
    return 1 + len(_BRANCH.findall(body)) + _match_arms(body)


def _params(text: str) -> list[str]:
    pieces: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(text):
        depth += _depth_step(text, i)
        if ch == "," and depth == 0:
            pieces.append(text[start:i])
            start = i + 1
    pieces.append(text[start:])
    return [p.strip() for p in pieces if p.strip()]


def _is_flag(param: str) -> bool:
    return _TYPE_COLON.split(param, maxsplit=1)[-1].strip() == "bool" and bool(_TYPE_COLON.search(param))


def _line(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _body_lines(text: str, span: _Span) -> int:
    inner = text[span.open + 1 : span.close]
    if not inner.strip():
        return 0
    first = span.open + 1 + len(inner) - len(inner.lstrip())
    last = span.open + len(inner.rstrip())
    return _line(text, last) - _line(text, first) + 1


def _without_nested(text: str, span: _Span, spans: list[_Span]) -> str:
    body = text[span.open : span.close + 1]
    for inner in spans:
        if span.open < inner.start and inner.close < span.close:
            a, b = inner.start - span.open, inner.close + 1 - span.open
            body = body[:a] + _blank(body[a:b]) + body[b:]
    return body


def _facts(text: str, span: _Span, spans: list[_Span]) -> FunctionFacts:
    args = [p for p in _params(span.params) if not _SELF.match(p)]
    return FunctionFacts(
        name=span.name,
        lines=_line(text, span.close) - _line(text, span.start) + 1,
        body_lines=_body_lines(text, span),
        complexity=complexity(_without_nested(text, span, spans)),
        arguments=len(args),
        flag_arguments=sum(_is_flag(p) for p in args),
    )


def read_functions(text: str) -> tuple[FunctionFacts, ...] | None:
    """One :class:`FunctionFacts` per ``fn`` with a body in a Rust text; None when the text cannot be read."""
    masked = mask(text)
    if masked is None:
        return None
    try:
        spans = _spans(masked)
    except _UnreadableError:
        return None
    return tuple(_facts(masked, s, spans) for s in spans)
