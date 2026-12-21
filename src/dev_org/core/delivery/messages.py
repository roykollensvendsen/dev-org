"""The delivery commit message: its trailers, its faults and the changelog expunge.

dev-org writes the delivery trailers (GIT-R7) onto every delivery commit,
judges each message against the machine message table (GIT-R3), and lets
its own changelog revert (GIT-R25) pass that check. The runner only calls
these rules; they live here, once (module map slice D2, issue #1512).

The rewrites that put those rules on the branch's history (the changelog
expunge, the trailer pass, the message check and its one hand-back) live
here too, as functions over the runner's ``HistoryTools`` (issue #1977).
"""

from __future__ import annotations

import pathlib
import re
import shlex
import subprocess
import sys
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from dev_org.agents.protocol import EngineError
from dev_org.core.delivery.dirty_rewrite import rewrite_keeping_uncommitted, set_aside_record
from dev_org.core.delivery.errors import DeliveryError
from dev_org.core.delivery.filter_branch import quiet_filter_branch_env

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.state.models import Attempt, Task

#: The keys dev-org writes on every delivery commit, in order (GIT-R7).
TRAILER_KEYS: tuple[str, ...] = ("Issue", "Attempt", "Engine", "Model", "Session")

#: The types the message table allows (committed.toml, script/imperative.py).
_ALLOWED_TYPES = frozenset(
    {"build", "chore", "ci", "docs", "feat", "fix", "perf", "refactor", "revert", "style", "test"}
)
#: The not-imperative vocabulary, from scripts/imperative.py (its source).
_IMP_VERBS = frozenset(  # "imperative verbs that happen to end like a past or a gerund"
    {
        "address",
        "bless",
        "bring",
        "cross",
        "discuss",
        "dismiss",
        "embed",
        "exceed",
        "express",
        "feed",
        "focus",
        "guess",
        "miss",
        "need",
        "pass",
        "ping",
        "press",
        "proceed",
        "process",
        "read",
        "ring",
        "seed",
        "shed",
        "sing",
        "speed",
        "spread",
        "string",
        "succeed",
        "toss",
    }
)
_IMP_PAST = frozenset(  # "irregular past tenses, which no ending gives away"
    {
        "began",
        "broke",
        "brought",
        "built",
        "came",
        "caught",
        "chose",
        "did",
        "drew",
        "fell",
        "found",
        "gave",
        "got",
        "grew",
        "held",
        "kept",
        "knew",
        "led",
        "left",
        "lost",
        "made",
        "met",
        "paid",
        "ran",
        "said",
        "saw",
        "sent",
        "showed",
        "sold",
        "spoke",
        "stood",
        "taught",
        "thought",
        "told",
        "took",
        "understood",
        "went",
        "won",
        "wrote",
    }
)
_IMP_PHRASES = frozenset(  # "words that open a phrase or a question, never an instruction"
    {
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "it",
        "there",
        "what",
        "which",
        "why",
        "how",
        "when",
        "where",
        "who",
        "whose",
    }
)
_NORWEGIAN = re.compile("[\u00e6\u00f8\u00e5\u00c6\u00d8\u00c5]")
_TYPE_RE = re.compile(r"^([a-z]+)(?:\([^)]*\))?!?: (.+)$")
_IDENTIFIER_RE = re.compile(r"#[0-9]+|\b(t-)?GH-[0-9]+\b")
_CLOSING_RE = re.compile(r"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\b:?\s+([\w.-]+/[\w.-]+)?#[0-9]+")
_TRAILER_LINE_RE = re.compile(r"^[A-Za-z-]+: ")
#: A changelog document: the bare name, or the name with a document suffix.
#: A source file such as ``history.py`` or ``news.py`` is code, never a
#: changelog (t-GH-2235), so only text formats count.
_CHANGELOG_RE = re.compile(
    r"^(changelog|changes|history|news)(\.(md|markdown|rst|txt|text|adoc|asciidoc|org))?$",
    re.IGNORECASE,
)

#: The subject of the commit dev-org makes to take a hand changelog edit out of
#: its own delivery before the push (t-GH-868 AC2). A changelog converges on
#: main by the operator's hand (GIT-R25), so an engine's edit to one is removed
#: and restored to main's content with a commit naming why, and the changelog
#: check never refuses dev-org's own pull request.
_CHANGELOG_EXPUNGE_SUBJECT = "fix: Take the changelog hand edit back out before pushing"

#: The message table's stated limits (spec/surfaces/commits-and-pull-requests.md).
_SUBJECT_LIMIT = 72  # characters a subject may be at most
_LINE_LIMIT = 100  # characters any line may be at most
_BODY_FIRST = 2  # the index where a message's body starts once subject and blank line are past
_BODY_LINES = 30  # a change this large must carry a body
_NUMSTAT_PARTS = 3  # git show --numstat prints "added\tdeleted\tpath"


def node_trailers(trailers: str, node: str | None) -> str:
    """The delivery trailers with a ``Node:`` line for a second machine (issue #1729).

    A delivery built on the loop's own machine (``local`` or none) keeps the
    trailers as they are.
    """
    if not node or node == "local":
        return trailers
    return f"{trailers}\nNode: {node}"


def delivery_trailers(*, issue: str, attempt: str, engine: str, model: str, session: str) -> str:
    """The delivery trailers, in order, each once (GIT-R7).

    dev-org writes these from its own record onto the end of every delivery
    commit before the message check. ``issue`` is the bare number (written
    as ``#<n>``), ``attempt`` this run's identity, ``engine`` the engine's
    name from dev-org's settings or the log's started line, ``model``
    the engine's own word (``unknown`` when it said none), and ``session``
    the attempt's own session identity (dev-org's ``ses-`` form, GIT-R7).
    """
    return "\n".join(
        (
            f"Issue: #{issue}",
            f"Attempt: {attempt}",
            f"Engine: {engine}",
            f"Model: {model}",
            f"Session: {session}",
        )
    )


def apply_delivery_trailers(message: str, trailers: str) -> str:
    """Append the delivery trailers to a message, replacing same-key lines.

    dev-org writes the four trailer keys it owns (GIT-R7), replacing any
    lines the engine already wrote with those keys, so the engine's own
    subject and body are never edited. A line git would not read as a trailer
    (``Signed-off-by:`` is kept, not replaced because it is not one of the
    four keys) stays where it is, as the spec's message table allows.
    """
    lines = message.rstrip("\n").splitlines()
    if not lines:
        return trailers + "\n"
    owned = {key.lower() for key in TRAILER_KEYS}

    def _owned_trailer(line: str) -> bool:
        """Whether a line carries one of dev-org's four owned trailer keys."""
        if not _TRAILER_LINE_RE.match(line):
            return False
        return line.split(":", 1)[0].lower() in owned

    subject_and_body = [line for line in lines if not _owned_trailer(line)]
    # A repeat pass on a message that already carries the trailers leaves
    # their blank separator line behind; drop trailing blanks so the fresh
    # trailers get exactly one blank line, once (GIT-R7 is idempotent: the
    # record keeps the same four keys in the same order).
    while subject_and_body and not subject_and_body[-1].strip():
        subject_and_body.pop()
    return "\n".join(subject_and_body) + "\n\n" + trailers + "\n"


def _trailer_keys(message: str) -> list[str]:
    """The keys of the message's trailer block, top-down.

    A trailer block is the last paragraph, when that paragraph is made only
    of ``Token: value`` lines (git's own convention for reading trailers).
    The subject line (e.g. ``docs: Something``) lives in its own paragraph,
    so it is never read as a trailer. An empty turn returns an empty list.
    """
    blocks = [block for block in message.rstrip("\n").split("\n\n") if block.strip()]
    if not blocks:
        return []
    last = blocks[-1].splitlines()
    if not last or not all(_TRAILER_LINE_RE.match(line) for line in last):
        return []
    return [line.split(":", 1)[0] for line in last]


def _is_changelog_expunge(message: str) -> bool:
    """Whether a commit message is dev-org's own changelog revert (t-GH-868 AC2).

    The one changelog commit dev-org adds to take a hand edit back out is not a
    hand edit: it restores the changelog to main and says why. The changelog
    check (GIT-R25) holds no fault for that single commit, and only that one.
    """
    return message.strip().splitlines()[0:1] == [_CHANGELOG_EXPUNGE_SUBJECT]


def message_faults(
    message: str,
    *,
    changed_lines: int = 0,
    file_names: tuple[str, ...] = (),
) -> list[str]:
    """The rows of the machine message table a message violates, one string each.

    One entry per row that fails, in the order of the table, each a plain
    sentence a commit's writer can act on. Rows that only warn (long
    sentences) and facts a single message cannot carry (a merge's parents)
    are left out. ``changed_lines`` and ``file_names`` are the change's
    diff counts, so ``body_missing`` and ``changelog_edited`` can judge a
    commit against what it actually changed.
    """
    faults = _subject_faults(message)
    lines = message.strip("\n").splitlines()

    # closing_keyword: no line but the last may hold a closing word before an
    # issue number (the PR's own Closes line lives in the PR body, not here).
    if any(_CLOSING_RE.search(line) for line in lines[:-1]):
        faults.append("closing_keyword: Hold no closing word before an issue number.")
    # body_missing: a commit that changes more than 30 lines must carry a body.
    if changed_lines > _BODY_LINES and not _body(message):
        faults.append("body_missing: Have a body when it changes more than 30 lines.")
    # trailers
    if _trailer_keys(message)[: len(TRAILER_KEYS)] != list(TRAILER_KEYS):
        faults.append("trailers: End with the trailers Issue, Attempt, Engine, Model and Session, in order.")
    # changelog_edited
    if any(_CHANGELOG_RE.match(pathlib.PurePosixPath(name).name) for name in file_names):
        fault = "changelog_edited: Change no changelog file."
        if fault not in faults:
            faults.append(fault)
    return faults


@dataclass(frozen=True)
class _Subject:
    """A message read once for the subject rows: its lines, first line and description.

    ``description`` is the text after a known type and its colon, and empty
    when the first line has no known type (the ``type`` row's fault).
    """

    message: str
    lines: tuple[str, ...]
    first: str
    description: str

    @classmethod
    def read(cls, message: str) -> _Subject:
        """Split a message into the parts the subject rows judge."""
        lines = tuple(message.strip("\n").splitlines())
        first = lines[0] if lines else ""
        match = _TYPE_RE.match(first)
        known = match is not None and match.group(1) in _ALLOWED_TYPES
        return cls(message, lines, first, match.group(2) if known and match else "")


def _no_type(subject: _Subject) -> bool:
    """The ``type`` fault: the first line opens with no known type and colon."""
    return not subject.description


def _lower_case_start(subject: _Subject) -> bool:
    """The ``subject_capital`` fault: the description after the type opens in lower case."""
    return bool(subject.description) and not subject.description[0].isupper()


def _full_stop(subject: _Subject) -> bool:
    """The ``subject_full_stop`` fault: the first line ends with a full stop."""
    return subject.first.rstrip().endswith(".")


def _long_subject(subject: _Subject) -> bool:
    """The ``subject_too_long`` fault: the first line passes 72 characters."""
    return len(subject.first.rstrip()) > _SUBJECT_LIMIT


def _not_imperative(subject: _Subject) -> bool:
    """The ``not_imperative`` fault: the first word is a phrase, a past or a gerund."""
    return bool(_imperative_offence(subject.first))


def _not_english(subject: _Subject) -> bool:
    """The ``not_english`` fault: the message holds a letter English never needs."""
    return bool(_NORWEGIAN.search(subject.message))


def _long_line(subject: _Subject) -> bool:
    """The ``line_too_long`` fault: some line of the message passes 100 characters."""
    return any(len(line) > _LINE_LIMIT for line in subject.lines)


def _fixup_or_wip(subject: _Subject) -> bool:
    """The ``fixup_or_wip`` fault: the first line marks a fixup, squash, amend or wip."""
    lower = subject.first.lower()
    return lower.startswith(("fixup!", "squash!", "amend!", "wip")) or lower.rstrip().endswith("wip")


def _no_blank_line(subject: _Subject) -> bool:
    """The ``no_blank_line`` fault: the second line of the message is not empty."""
    return len(subject.lines) >= _BODY_FIRST and bool(subject.lines[1].strip())


def _identifier(subject: _Subject) -> bool:
    """The ``identifier_in_subject`` fault: the description names an issue or task number."""
    return bool(_IDENTIFIER_RE.search(subject.description))


#: The subject rows of the message table, in its order: the test and its fault.
_SUBJECT_ROWS: tuple[tuple[Callable[[_Subject], bool], str], ...] = (
    (_no_type, "type: Start with a type, a colon and one space."),
    (_lower_case_start, "subject_capital: Start the subject with a capital letter, after the type."),
    (_full_stop, "subject_full_stop: Not end the first line with a full stop."),
    (_long_subject, "subject_too_long: Keep the first line at 72 characters or fewer."),
    (
        _not_imperative,
        "not_imperative: Open the subject with an instruction, not a phrase, a past or a gerund.",
    ),
    (_not_english, "not_english: Hold none of the letters English never needs."),
    (_long_line, "line_too_long: Keep every line at 100 characters or fewer."),
    (_fixup_or_wip, "fixup_or_wip: Be no fixup, squash, wip or merge commit."),
    (_no_blank_line, "no_blank_line: Leave the first line's follower empty (a blank second line)."),
    (_identifier, "identifier_in_subject: Keep identifiers out of the first line."),
)


def _subject_faults(message: str) -> list[str]:
    """The faults of the message table's subject rows, in the table's order."""
    subject = _Subject.read(message)
    return [fault for found, fault in _SUBJECT_ROWS if found(subject)]


def _body(message: str) -> str:
    """The message's body: everything after the subject's blank line.

    The body is what stands between the blank line after the subject and the
    trailers (the message table's definition). A message with no blank second
    line, or with only trailers after it, has no body.
    """
    lines = message.strip("\n").splitlines()
    if len(lines) < _BODY_FIRST or lines[1].strip():
        return ""
    return "\n".join(lines[_BODY_FIRST:]).strip()


def _imperative_offence(subject: str) -> str | None:
    """Say what is wrong with a subject's first word, or nothing.

    The same test as scripts/imperative.py, the file that owns this rule and
    the vocabulary: a subject that opens a phrase, a past tense or a gerund
    does not complete "if applied, this commit will ...".
    """
    m = re.match(r"^(?:\w+(?:\([^)]*\))?!?:\s*)?(\w+)", subject)
    if not m:
        return None
    word = m.group(1).lower()
    if word in _IMP_VERBS:
        return None
    ends_past = word.endswith(("ing", "ed")) or (word.endswith("s") and not word.endswith("ss"))
    if word in _IMP_PHRASES or word in _IMP_PAST or ends_past:
        return word
    return None


def _numstat(output: str) -> tuple[int, list[str]]:
    r"""The diff's added+deleted lines and changed file names, from numstat.

    ``git show --numstat`` prints ``added\tdeleted\tpath`` per file and
    ``-`` for a binary file (counted as 0, per the message table). Returns
    the total line change and the file names, for the ``body_missing`` and
    ``changelog_edited`` rows.
    """
    changed = 0
    names: list[str] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < _NUMSTAT_PARTS:
            continue
        added, deleted, path = parts[0], parts[1], parts[2].strip()
        changed += sum(int(n) for n in (added, deleted) if n.isdigit())
        if path:
            names.append(path)
    return changed, names


#: Folders a tool writes while it runs; dev-org takes them out of every delivery commit (issue #943).
NEVER_STAGED = (".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__")
_CACHE_FILTER = "git rm -r -q --cached --ignore-unmatch -- " + " ".join(
    f"'*{name}/*'" for name in NEVER_STAGED
)


@dataclass(frozen=True)
class HistoryTools:
    """The runner's state a history rewrite needs: its git, where it runs, and its trace."""

    git: Callable[..., str]
    git_bin: Callable[[], str]
    cwd: Callable[[], pathlib.Path]
    emit: Callable[[dict[str, object]], None]

    def base(self) -> str:
        """The main the delivery range starts from: origin's when there is a remote."""
        return "origin/main" if self.git("remote").strip() else "main"


def expunge_changelog_edits(tools: HistoryTools, branch: str) -> None:
    """Take a hand changelog edit out of the delivery before the push.

    A changelog converges on main by the operator's hand (GIT-R25); a change
    the engine made to one must not stay on dev-org's own branch or the
    changelog check refuses the delivery (t-GH-868 AC2). When the delivery
    range changed a changelog file, this rewrites the range so the changelog
    stays at main's content in every commit (the edit is taken out of the
    work), then records an empty commit naming why, so the check passes and
    the purpose is on the log. Nothing is changed when the range touched no
    changelog file.
    """
    base = tools.base()
    try:
        changed = tools.git("diff", "--name-only", f"{base}..{branch}")
    except DeliveryError:
        return
    changelogs = [
        name.strip()
        for name in changed.splitlines()
        if name.strip() and _CHANGELOG_RE.match(pathlib.PurePosixPath(name.strip()).name)
    ]
    if not changelogs:
        return
    rewrite_changelog_to_main(tools, base=base, branch=branch, changelogs=changelogs)
    # The rewrite removed the edit from every commit; the one empty commit
    # with the explanatory subject records why, and changes no file, so the
    # changelog check still passes for it.
    tools.git("commit", "--allow-empty", "-m", _CHANGELOG_EXPUNGE_SUBJECT)


def rewrite_changelog_to_main(tools: HistoryTools, *, base: str, branch: str, changelogs: list[str]) -> None:
    """Rewrite the delivery range so every changelog file is main's.

    ``git filter-branch`` re-applies the range, and its ``--tree-filter``
    runs once per commit against that commit's working tree; checking out
    the changelog paths from ``base`` makes every commit in the delivery
    carry exactly the operator's changelog content, so the hand edit is gone
    from history. A changelog main has is checked out from main; one the
    delivery added and main lacks is removed (t-GH-2235), since checking it
    out from main would fail.
    """
    tree_filter = changelog_tree_filter(tools, base=base, changelogs=changelogs)
    argv = [tools.git_bin(), "filter-branch", "-f", "--tree-filter", tree_filter, "--", f"{base}..{branch}"]
    quiet = {"env": quiet_filter_branch_env(), "capture_output": True, "text": True, "check": False}
    done = partial(subprocess.run, argv, cwd=tools.cwd(), timeout=120, **quiet)()
    if done.returncode != 0:
        detail = done.stderr.strip()[-200:]
        message = f"could not take the changelog edit out of the delivery: {detail}"
        raise DeliveryError(message)


def changelog_tree_filter(tools: HistoryTools, *, base: str, changelogs: list[str]) -> str:
    """The shell step that sets each changelog path to main's state in one commit.

    A path main has is checked out from ``base``; a path main lacks is
    removed, so a delivery that adds a new changelog loses it, not the rewrite.
    """
    on_main = [path for path in changelogs if _on_base(tools, base, path)]
    steps = []
    if on_main:
        steps.append(f"git checkout {shlex.quote(base)} -- " + " ".join(map(shlex.quote, on_main)))
    added = [path for path in changelogs if path not in on_main]
    if added:
        steps.append("rm -f -- " + " ".join(map(shlex.quote, added)))
    return " && ".join(steps)


def _on_base(tools: HistoryTools, base: str, path: str) -> bool:
    """Whether ``base`` holds a file at ``path``."""
    try:
        tools.git("cat-file", "-e", f"{base}:{path}")
    except DeliveryError:
        return False
    return True


def ensure_delivery_trailers(tools: HistoryTools, branch: str, *, trailers: str, ids: dict[str, str]) -> None:
    """Write the delivery trailers onto every delivery commit (GIT-R7).

    dev-org ends each commit in the delivery range with ``Issue``,
    ``Attempt``, ``Engine``, ``Model`` and ``Session``, in order, once
    each, from its own record (``trailers``), replacing any lines the
    engine already used those keys for. The rewrite changes only the
    message lines, never a tree. ``ids`` names the task and attempt on the
    trace record of any work set aside around the rewrite.
    """
    base = tools.base()
    subjects = tools.git("log", "--format=%h", f"{base}..{branch}").splitlines()
    if not subjects:
        return  # no delivery commits (a test engine made none); nothing to write
    script = trailer_filter_script(trailers)
    # A tool's cache folder is never part of a change (issue #943): it is
    # taken out of every delivery commit here. Uncommitted work is set aside
    # around the rewrite and put back, so it never blocks it (issue #1680).
    argv = [tools.git_bin(), "filter-branch", "-f", "--prune-empty", "--index-filter", _CACHE_FILTER]
    argv += ["--msg-filter", f"{sys.executable} {script}", "--", f"{base}..{branch}"]
    quiet = {"env": quiet_filter_branch_env(), "capture_output": True, "text": True, "check": False}
    run = partial(subprocess.run, argv, cwd=tools.cwd(), timeout=120, **quiet)
    try:
        done, kept = rewrite_keeping_uncommitted(tools.git, branch, run)
    finally:
        pathlib.Path(script).unlink(missing_ok=True)
    if kept is not None:
        tools.emit(set_aside_record(kept, branch=branch, **ids))
    if done.returncode != 0:
        detail = done.stderr.strip()[-200:]
        message = f"could not write the delivery trailers: {detail}"
        raise DeliveryError(message)


def trailer_filter_script(trailers: str) -> str:
    """A temporary msg-filter script that appends the delivery trailers.

    filter-branch runs its msg-filter through a shell, so a ``-c "..."`
    program with embedded quotes does not survive it; a plain script path
    does. The script carries the trailer rule inline and never imports
    the package, so it runs in any workspace and interpreter whether or
    not dev-org is importable there. It replaces any line with one of the
    owned keys and keeps every other line exactly as it was.
    """
    keys = "{" + ", ".join(repr(key.lower()) for key in TRAILER_KEYS) + "}"
    trailer_literal = repr(trailers)
    source = (
        "import sys\n"
        f"KEYS = {keys}\n"
        f"TRAILERS = {trailer_literal}\n"
        "def owned(line):\n"
        '    head, _, _ = line.partition(":")\n'
        "    return head.strip().lower() in KEYS\n"
        "def main():\n"
        '    lines = sys.stdin.read().rstrip("\\n").splitlines()\n'
        "    kept = [line for line in lines if not owned(line)]\n"
        # A repeat pass on a message that already carries the trailers
        # leaves their blank separator line behind; drop trailing blanks so
        # the fresh trailers get exactly one blank line, once (GIT-R7 is
        # idempotent: the record keeps the same keys in the same order).
        "    while kept and not kept[-1].strip():\n"
        "        kept.pop()\n"
        "    if not kept:\n"
        '        sys.stdout.write(TRAILERS + "\\n")\n'
        "    else:\n"
        '        sys.stdout.write("\\n".join(kept) + "\\n\\n" + TRAILERS + "\\n")\n'
        "main()\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fetch:
        fetch.write(source)
    return fetch.name


def check_delivery_messages(tools: HistoryTools, branch: str) -> None:
    """Run the whole message table over the delivery commits (GIT-R3).

    Every commit in the delivery range is judged against every row of
    the machine-checked message table that applies. A row that fails is
    printed to stderr, one line per fault, and the delivery refuses here
    (before anything is pushed) so the engine or the next attempt reads
    the faults and rewrites the message. A clean range is silent.
    """
    faults = delivery_message_faults(tools, branch)
    if not faults:
        return
    for fault in faults:
        sys.stderr.write(fault + "\n")
    detail = f"the delivery's commit messages fail the message table ({len(faults)} fault(s))"
    raise DeliveryError(detail)


def delivery_message_faults(tools: HistoryTools, branch: str) -> list[str]:
    """Each message-table fault on the delivery commits, one line per fault."""
    shas = tools.git("log", "--format=%H", f"{tools.base()}..{branch}").splitlines()
    faults: list[str] = []
    for sha in shas:
        message = tools.git("log", "-1", "--format=%B", sha)
        changed_lines, names = _numstat(tools.git("show", "--numstat", "--format=", sha))
        # The one changelog revert dev-org itself made (t-GH-868 AC2) is not
        # a hand edit: it restores the changelog to main and says why, so the
        # changelog check holds no fault for that single commit.
        judged_names: tuple[str, ...] = tuple(names)
        if _is_changelog_expunge(message):
            judged_names = tuple(
                name for name in names if not _CHANGELOG_RE.match(pathlib.PurePosixPath(name).name)
            )
        faults.extend(
            f"{sha[:8]}: {fault}"
            for fault in message_faults(message, changed_lines=changed_lines, file_names=judged_names)
        )
    return faults


@dataclass(frozen=True)
class Mending:
    """What one hand-back of the refused messages needs from the runner (issue #943)."""

    task: Task
    attempt: Attempt
    #: Give the engine one turn with this mandate; an engine error there is not a new stop.
    engine_turn: Callable[[str], object]
    #: Write the delivery trailers again after the engine rewrote the messages.
    retrail: Callable[[], None]


def mend_delivery_messages(tools: HistoryTools, branch: str, mending: Mending) -> None:
    """Give the engine one turn to rewrite the commit messages the table refused (issue #943).

    The engine wrote the messages and knows what each change is for, so it
    rewrites them; dev-org only names the faults. A turn that fails is not
    a new stop: the message check that follows decides.
    """
    faults = delivery_message_faults(tools, branch)
    if not faults:
        check_delivery_messages(tools, branch)
        return
    mandate = (
        "The commit messages on this branch fail dev-org's message table. "
        "Rewrite only the messages (git rebase with reword, or git commit "
        "--amend for the last one); change no file. Keep every subject at "
        f"most {_SUBJECT_LIMIT} characters. The faults:\n" + "\n".join(faults)
    )
    task, attempt = mending.task, mending.attempt
    tools.emit(
        {
            "event_type": "commit_messages.handed_back",
            "task_id": task.id,
            "attempt_id": attempt.id,
            "external_id": task.external_id,
            "source": "dev-org",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"faults": faults},
        }
    )
    with suppress(EngineError):
        mending.engine_turn(mandate)
    mending.retrail()
    check_delivery_messages(tools, branch)
