"""The names dev-org gives its branches, its keep tags, and the files a script writes.

Both the GitHub adapter and the core's delivery and merge services need these
rules. Keeping them in one small module lets the adapter use them without
depending on the large delivery, merge and keep files (module map, slice S0;
issue #1992 moved the keep tag names here from ``core/keep.py``).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The longest slug a delivery branch may carry (the message table of
#: spec/surfaces/commits-and-pull-requests.md).
SLUG_LIMIT = 30

#: The files a script generates and the command that regenerates them, so a
#: conflict in one can be repaired by taking main's version and running the
#: script again instead of resolving by hand (t-GH-868 AC1). ``spec/README.md``
#: holds the rule counts that ``scripts/spec_pages.py`` rewrites. The layer
#: diagram's stamp names the commit it was drawn on, so two branches that redraw
#: it always clash there (issue #4231). A file listed here is machine-owned:
#: a person's resolution of it is never needed.
GENERATED_FILES: Mapping[str, str] = {
    "spec/README.md": "python scripts/spec_pages.py --write",
    "docs/architecture/layers-and-imports.md": "uv run python scripts/layer_diagram.py",
}

#: The files that are a JSON map whose clash is repaired key by key (issue
#: #3639). ``.test_durations`` maps each test to its measured seconds, and any
#: measured time is a good one, so both sides' keys are kept and main's value
#: wins where both have one.
KEYWISE_MERGED_FILES: frozenset[str] = frozenset({".test_durations"})

#: How a mend's issue title begins: the main watch writes it, and the conflict
#: step reads it to keep main's side of the lines a mend fixed (issue #4243).
MEND_TITLE_MARK = "Main is red"


def merge_json_maps(main_text: str, branch_text: str) -> str:
    """Join two JSON maps key by key: every key of both, main's value where both have one.

    The result is written the way ``scripts/ci_durations.py`` writes the file
    (sorted keys, four-space indent, one closing newline). Either side that is
    not valid JSON raises ``ValueError`` and one that is not an object
    ``TypeError``, so a broken file is never guessed at.
    """
    main_map = _json_map(main_text, "main")
    branch_map = _json_map(branch_text, "the branch")
    joined = {**branch_map, **main_map}
    return json.dumps(joined, sort_keys=True, indent=4) + "\n"


def _json_map(text: str, side: str) -> dict[str, object]:
    """The JSON object ``text`` holds; ``ValueError`` naming ``side`` when it holds none."""
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError as error:
        msg = f"{side}'s side is not valid JSON: {error}"
        raise ValueError(msg) from error
    if not isinstance(loaded, dict):
        msg = f"{side}'s side is not a JSON object"
        raise TypeError(msg)
    return loaded


#: The one hand-written file whose neighbouring edits the conflict step resolves
#: (t-GH-868, issue #4249): a folder guide. Two deliveries that change files
#: listed next to each other in a guide each edit one line, and git counts those
#: neighbouring edits as one conflict even when they touch different base lines.
#: A guide's conflict is resolved by writing both sides' changes when they cover
#: separate base lines; an overlapping base line still aborts. The rule that the
#: conflict step never resolves hand-written files names this one exception.
GUIDE_FILE_NAME = "AGENTS.md"


def is_folder_guide(path: str) -> bool:
    """Whether ``path`` is a folder guide (``**/AGENTS.md``) the conflict step resolves by line.

    This is the one hand-written file whose neighbouring edits are resolved
    (issue #4249); the conflict step names it as its only exception (t-GH-868).
    """
    return path == GUIDE_FILE_NAME or path.endswith("/" + GUIDE_FILE_NAME)


def merge_guide_edits(main_text: str, branch_text: str, base_text: str) -> str | None:
    """Merge two sides' edits to a folder guide that touch separate base lines.

    Returns the text carrying both sides' changes when every base line one side
    changed was left alone by the other (neighbouring edits are allowed);
    ``None`` when a base line changed on both sides, so the conflict needs
    judgement and the rebase must abort (t-GH-868). The newline the base ends
    with is kept.
    """
    base = base_text.splitlines()
    main_removed, main_ops = _guide_ops(base, main_text.splitlines())
    branch_removed, branch_ops = _guide_ops(base, branch_text.splitlines())
    shared = main_removed & branch_removed
    if shared:
        # Both sides only appending words to one line, as two new names on the
        # test command, is joined: main's words first (issue #5149).
        joined = _join_appended_lines(base, main_ops, branch_ops, shared)
        if joined is None:
            return None
        main_ops, branch_ops = joined
        main_removed -= shared
        branch_removed -= shared
    if _inserts_inside(main_ops, branch_removed) or _inserts_inside(branch_ops, main_removed):
        return None
    merged = _apply_guide_ops(base, main_ops + branch_ops)
    return "\n".join(merged) + ("\n" if base_text.endswith("\n") else "")


_Op = tuple[int, int, list[str]]


def _join_appended_lines(
    base: list[str], main_ops: list[_Op], branch_ops: list[_Op], shared: set[int]
) -> tuple[list[_Op], list[_Op]] | None:
    """Both sides' ops with each shared base line joined into one op on main's side.

    ``None`` unless every shared line is one base line that each side rewrote
    to a single line, only by appending words to its end.
    """
    main_by_line = {op[0]: op for op in main_ops if op[1] == op[0] + 1 and len(op[2]) == 1}
    branch_by_line = {op[0]: op for op in branch_ops if op[1] == op[0] + 1 and len(op[2]) == 1}
    if not shared <= main_by_line.keys() & branch_by_line.keys():
        return None
    joined: dict[int, _Op] = {}
    for line in sorted(shared):
        text = join_appended_words(base[line], main_by_line[line][2][0], branch_by_line[line][2][0])
        if text is None:
            return None
        joined[line] = (line, line + 1, [text])
    return _without_lines(main_ops, shared) + list(joined.values()), _without_lines(branch_ops, shared)


def _without_lines(ops: list[_Op], lines: set[int]) -> list[_Op]:
    """``ops`` without the one-line rewrites of ``lines``."""
    return [op for op in ops if op[0] not in lines or op[1] != op[0] + 1]


def join_appended_words(base_line: str, main_line: str, branch_line: str) -> str | None:
    """``base_line`` with main's appended words, then the branch's; ``None`` for any other change.

    Each side must keep the whole base line and add whitespace-led words after
    its last word, before any closing marks such as a backtick, the way a
    delivery adds a test to a guide's test command.
    """
    end = len(base_line.rstrip(_CLOSING_MARKS))
    main_added = _appended_words(base_line, main_line, end)
    branch_added = _appended_words(base_line, branch_line, end)
    if main_added is None or branch_added is None:
        return None
    if main_added == branch_added:
        return main_line
    return base_line[:end] + main_added + branch_added + base_line[end:]


#: The marks that may close a line after its last word, like a code span's backtick.
_CLOSING_MARKS = "`'\".)]"


def _appended_words(base_line: str, line: str, end: int) -> str | None:
    """What ``line`` inserts at ``end`` of ``base_line``, when it only adds whitespace-led words."""
    tail = base_line[end:]
    added = line[end : len(line) - len(tail)]
    unchanged = line.startswith(base_line[:end]) and line.endswith(tail) and len(line) > len(base_line)
    if not unchanged or not added[:1].isspace():
        return None
    return added


def _guide_ops(base: list[str], side: list[str]) -> tuple[set[int], list[tuple[int, int, list[str]]]]:
    """The base lines ``side`` changed and its edits, as (anchor, end, replacement) ops.

    An op says ``side`` replaced base lines ``anchor..end`` (or inserted at
    ``anchor`` when equal) with ``replacement``. ``SequenceMatcher`` lines up
    the unchanged lines of each side, so an edit that moved nothing else keeps
    its own base lines.
    """
    removed: set[int] = set()
    ops: list[tuple[int, int, list[str]]] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, base, side).get_opcodes():
        if tag == "equal":
            continue
        removed.update(range(i1, i2))
        ops.append((i1, i2, side[j1:j2]))
    return removed, ops


def _inserts_inside(ops: list[tuple[int, int, list[str]]], removed: set[int]) -> bool:
    """Whether a pure insertion in ``ops`` lands between two base lines the other side replaced.

    Such an insertion sits inside the other side's rewrite, so where it belongs
    needs judgement, like an overlapping base line.
    """
    inserts = [anchor for anchor, end, _lines in ops if anchor == end]
    return any({anchor - 1, anchor} <= removed for anchor in inserts)


#: A folder's module file, whose ``tests = [...]`` list two deliveries both
#: append to (issue #5149).
MODULE_FILE_NAME = "module.toml"

#: The ``tests = [...]`` list of a module file, one entry per line.
_TESTS_LIST = re.compile(r"^tests = \[\n(?P<body>(?:[ \t]+\"[^\"\n]*\",?\n)*)\]$", re.MULTILINE)
_TESTS_MARK = "tests = <the joined tests list>"


def is_module_file(path: str) -> bool:
    """Whether ``path`` is a folder's ``module.toml``, whose test list the conflict step joins."""
    return path == MODULE_FILE_NAME or path.endswith("/" + MODULE_FILE_NAME)


def merge_module_lists(main_text: str, branch_text: str, base_text: str) -> str | None:
    """Join two sides of a ``module.toml`` that each only added entries to its ``tests`` list.

    The list holds main's entries, then the branch's new ones, none twice. The
    rest of the file is merged by the guide's line rule; ``None`` when a side
    removed a base entry, a list is missing, or the rest clashed, so the rebase
    aborts (issue #5149).
    """
    lists = [_tests_list(text) for text in (base_text, main_text, branch_text)]
    if None in lists:
        return None
    base_list, main_list, branch_list = (found or [] for found in lists)
    if not set(base_list) <= set(main_list) or not set(base_list) <= set(branch_list):
        return None
    rest = merge_guide_edits(_mark_list(main_text), _mark_list(branch_text), _mark_list(base_text))
    if rest is None or rest.count(_TESTS_MARK) != 1:
        return None
    joined = dict.fromkeys(main_list + branch_list)
    lines = "".join(f'    "{entry}",\n' for entry in joined)
    return rest.replace(_TESTS_MARK, f"tests = [\n{lines}]")


def _tests_list(text: str) -> list[str] | None:
    """The entries of ``text``'s ``tests`` list in order, or ``None`` when it has none."""
    found = _TESTS_LIST.search(text)
    if found is None:
        return None
    return re.findall(r"\"([^\"\n]*)\"", found.group("body"))


def _mark_list(text: str) -> str:
    """``text`` with its ``tests`` list replaced by one marker line."""
    return _TESTS_LIST.sub(_TESTS_MARK, text, count=1)


def _apply_guide_ops(base: list[str], ops: list[tuple[int, int, list[str]]]) -> list[str]:
    """Write ``base`` with every edit applied, in base order, skipping replaced base lines."""
    result: list[str] = []
    cursor = 0
    for anchor, end, replacement in sorted(ops, key=lambda op: (op[0], op[1])):
        while cursor < anchor:
            result.append(base[cursor])
            cursor += 1
        cursor = max(cursor, end)
        result.extend(replacement)
    result.extend(base[cursor:])
    return result


def is_delivery_branch(name: str) -> bool:
    """Whether a branch name is one dev-org would have made (GIT-E8).

    The pattern ``devorg/([1-9][0-9]*)-([a-z0-9]+(-[a-z0-9]+)*)`` with the slug
    between 1 and 30 characters matches only dev-org's own delivery branches.
    A person's branch (``fix/13-decimals``), the generation-1 form
    (``devorg-t-GH-13-fix``), a zero-padded number (``devorg/013-...``) and a
    capitalised or underscored slug are all refused, so dev-org pushes to and
    deletes only a branch its own naming made (GIT-R2).
    """
    match = re.fullmatch(r"devorg/([1-9][0-9]*)-([a-z0-9]+(-[a-z0-9]+)*)", name)
    return match is not None and 1 <= len(match.group(2)) <= SLUG_LIMIT


#: The name of the main branch every pull request merges into (DEL-R5).
MAIN_BRANCH = "main"


def push_refusal(branch: str, default_branch: str | None = None) -> str | None:
    """Why dev-org must not push ``branch``, or None when it may (DEL-R5, GIT-R2).

    The main branch, and the repository's default branch whatever its name,
    change only when a pull request merges, so a push to either is refused
    first and by name. Any other branch that GIT-E8 did not name is refused too.
    """
    if branch in {MAIN_BRANCH, default_branch}:
        return (
            f"refusing to push {branch!r}: it is the repository's main or default "
            "branch, which changes only when a pull request merges (DEL-R5)"
        )
    if not is_delivery_branch(branch):
        return (
            f"refusing to push {branch!r}: it is not a delivery branch of "
            "the pattern dev-org names its own deliveries with (GIT-E8)"
        )
    return None


def is_own_branch(name: str) -> bool:
    """Whether a pull request's branch is one dev-org's own delivery opens (GIT-R22).

    Every delivery branch, old form and new, starts with ``devorg``. Any other
    branch is a person's work, so dev-org never merges a pull request on it,
    and the stall watch never calls it forgotten. This is wider than
    :func:`is_delivery_branch`, which guards pushes and deletes.
    """
    return name.startswith("devorg")


#: Every branch shape dev-org makes, each with the issue number as its one group:
#: a delivery (``devorg/<n>-<slug>``), the generation-1 delivery
#: (``devorg-t-GH-<n>-fix``) and a flow diagnosis's fix
#: (``devorg/diagnosis-<n>-<cause>``, ``core/failure_diagnosis.py``; issue #5277).
_ISSUE_SHAPES = (
    re.compile(r"devorg/diagnosis-([0-9]+)(?:-.*)?"),
    re.compile(r"devorg-t-GH-([0-9]+)(?:-.*)?"),
    re.compile(r"devorg/([0-9]+)(?:-.*)?"),
)

#: The prefix of a flow diagnosis's fix branch.
DIAGNOSIS_PREFIX = "devorg/diagnosis-"


def issue_number_from_branch(branch: str) -> str | None:
    """The issue number any branch dev-org makes names, or None.

    This is the one reader of the number for every shape in
    :data:`_ISSUE_SHAPES`: a delivery, the generation-1 delivery, and a flow
    diagnosis's fix. Before issue #5277 a diagnosis branch was read as the
    issue ``diagnosis``. A person's branch, or a dev-org branch whose number is
    not a number, yields None, so nothing asks the board for a word.
    """
    text = str(branch or "")
    for shape in _ISSUE_SHAPES:
        match = shape.fullmatch(text)
        if match is not None:
            return match.group(1)
    return None


def is_diagnosis_branch(name: str) -> bool:
    """Whether ``name`` is a flow diagnosis's fix branch that names an issue (issue #5277)."""
    return name.startswith(DIAGNOSIS_PREFIX) and issue_number_from_branch(name) is not None


def delivery_branch(external_id: str, slug: str | None = None) -> str:
    """One branch per delivery: ``devorg/<issue>-<slug>`` (GIT-R1, GIT-E8).

    Shared by the runner (which creates the branch), the delivery entry
    (which names the branch in its durable lease) and the branch guard
    (which recognizes dev-org's own branches for push and delete), so the
    three never diverge (issue #168). The number is read from the external
    id, whatever prefix it carries; ``slug`` is the issue's short name or
    title (any ``None`` or empty slug becomes ``issue``, GIT-R1's empty
    result). The result always matches the pattern of GIT-E8.
    """
    number = _issue_number(external_id)
    return f"devorg/{number}-{issue_slug(slug or '')}"


def branch_for_pick(issue: object) -> str:
    """The one branch a picked issue's delivery lands on (GIT-R2, t-GH-501).

    The measure of a delivered PR needs the delivery's branch to find the PR
    on the gateway; naming that branch is shared with the runner so the two
    never diverge. Accepts any issue carrying ``external_id``, ``body`` and
    ``title`` in the shape the loop picks (a ``BoardIssue``); the slug is the
    same ``Short name:`` line or title the runner reads, and the number is the
    trailing number of the external id, so the branch matches the one the
    runner created however the id is written.
    """
    return delivery_branch(
        str(getattr(issue, "external_id", "") or ""),
        slug=_branch_slug(
            {
                "body": str(getattr(issue, "body", "") or ""),
                "title": str(getattr(issue, "title", "") or ""),
            }
        ),
    )


def _issue_number(external_id: str) -> str:
    """The issue's bare number, read from an id string of any prefix form.

    Accepts ``77``, ``GH-77`` and ``t-GH-77`` alike: the number is the only
    part programs read (GIT-R2), so the branch name is stable whichever of
    those forms the caller has in hand.
    """
    match = re.search(r"(\d+)\s*$", external_id)
    if match is None:
        message = f"no issue number in {external_id!r}; cannot name a delivery branch"
        raise DeliveryError(message)
    return match.group(1)


def _branch_slug(issue: Mapping[str, object]) -> str:
    """The slug the branch is made from: the issue's short-name line or title.

    GIT-R1: the slug comes from the issue's ``Short name: <words>`` line, or
    from its title when it has none. The parser is deliberately lenient for
    the slice; it reads a ``Short name:`` line wherever it stands and falls
    back to the title, so a body without the line still names its branch.
    """
    body = str(issue.get("body") or "")
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("short name:"):
            return stripped.split(":", 1)[1].strip()
    return str(issue.get("title") or "")


def issue_slug(raw: str) -> str:
    """The ``<slug>`` of a delivery branch, from the issue's short name or title.

    GIT-R1: lower-case the text, turn every run of characters outside a-z and
    0-9 into one hyphen, drop hyphens at both ends, keep the longest run of
    whole words that fits in 30 characters (a first word longer than that is
    cut at 30), and an empty result is ``issue``.
    """
    lowered = raw.lower()
    dashed = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if not dashed:
        return "issue"
    if len(dashed) <= SLUG_LIMIT:
        return dashed
    first = dashed.split("-", 1)[0]
    if len(first) > SLUG_LIMIT:
        return first[:SLUG_LIMIT]
    # Keep the longest run of whole words that fits in 30 characters.
    words = dashed.split("-")
    kept: list[str] = []
    length = 0
    for word in words:
        extra = len(word) + (1 if kept else 0)
        if length + extra > SLUG_LIMIT:
            break
        kept.append(word)
        length += extra
    return "-".join(kept)


#: The tag family beneath which a branch head is preserved before it is
#: overwritten or deleted. ``partial`` names a released partial/draft delivery,
#: ``replaced`` a head a force-push overwrites. Both are worker tags that callers
#: find on origin (and that the version tooling already skips).
PARTIAL_PREFIX = "partial"
REPLACED_PREFIX = "replaced"


def keep_tag(prefix: str, subject: str, when: datetime | None = None) -> str:
    """One stable tag name preserving a ref's head before it is destroyed (BH3).

    ``partial/<subject>/<utc>`` names a released partial delivery; ``replaced/<subject>/<utc>``
    a head a force-push overwrites. The subject is the issue number or the
    branch that would otherwise be lost; the seconds-resolution UTC time makes
    repeated keeps of the same subject each get their own tag, never
    overwriting an earlier one. ``prefix`` is one of :data:`PARTIAL_PREFIX` or
    :data:`REPLACED_PREFIX`.
    """
    moment = when if when is not None else datetime.now(UTC)
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}/{subject}/{stamp}"


__all__ = [
    "GENERATED_FILES",
    "KEYWISE_MERGED_FILES",
    "PARTIAL_PREFIX",
    "REPLACED_PREFIX",
    "SLUG_LIMIT",
    "branch_for_pick",
    "delivery_branch",
    "is_delivery_branch",
    "is_diagnosis_branch",
    "is_folder_guide",
    "is_module_file",
    "is_own_branch",
    "issue_number_from_branch",
    "issue_slug",
    "join_appended_words",
    "keep_tag",
    "merge_guide_edits",
    "merge_json_maps",
    "merge_module_lists",
]
