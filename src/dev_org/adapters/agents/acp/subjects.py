"""The engine's own commit subjects, made to follow the project's commit rules.

The engine is told to commit each logical step itself, and nothing else
checks the subjects it writes. A lowercase or over-long subject fails the
delivery's commits check and blocks its own pull request (issue #227). These
functions rewrite such subjects before the branch is pushed, keeping every
change; the ACP adapter calls them (slice A2 of the module map, issue #1742).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess as sp
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    from collections.abc import Callable

#: Conventional-commits subject limit (committed.toml ``subject_length = 72``).
#: A delivery's own commit subject may never exceed it, or the delivery's
#: commits CI check blocks the PR (issue #204).
SUBJECT_LIMIT = 72

#: The leading conventional-commits type token of a subject ("feat: rest",
#: "revert: rest", "feat(scope)!: rest"). The type stays lowercase; committed's
#: capitalization rule (``subject_capitalized``) applies to the descriptive
#: word after it.
_SUBJECT_TYPE = re.compile(r"^([a-z][\w-]*(?:\([^)]*\))?!?:)(.*)$", re.DOTALL)


def subject_is_compliant(subject: str) -> bool:
    """Whether a subject passes committed's capitalization and length rules.

    The two rules that block a delivery's own PR (issue #227): the
    descriptive word after an optional type token must start uppercase
    (``subject_capitalized``) and the whole subject must fit committed's
    ``subject_length = 72`` (issue #204). Anything else about the subject
    (imperative grammar, punctuation) is out of scope here.
    """
    subject = subject.strip()
    if not subject or len(subject) > SUBJECT_LIMIT:
        return False
    match = _SUBJECT_TYPE.match(subject)
    rest = (match.group(2) if match else subject).lstrip()
    return bool(rest) and not rest[0].islower()


def normalize_subject(subject: str) -> str:
    """Rewrite one subject into a committed-compliant form, deterministically.

    Keeps an existing conventional type token (lowercase, as committed
    requires) and rewrites only the descriptive part: the first word is
    capitalized (issue #227, the lowercase ``make`` live failure) and the
    subject is cut at a word boundary when it would exceed the 72-char
    limit (issue #204). The change itself is untouched: only the message
    line changes, never the tree.
    """
    subject = subject.strip()
    if not subject:
        return subject
    match = _SUBJECT_TYPE.match(subject)
    head = match.group(1) if match else ""
    rest = (match.group(2) if match else subject).strip()
    if not head:
        return rest[:SUBJECT_LIMIT].rstrip()
    if rest and rest[0].islower():
        rest = rest[0].upper() + rest[1:]
    # The whole subject is "type: description"; leave room for the type and
    # its ": " so the result fits the 72-char limit, then cut the
    # description at the last whole word before the limit.
    room = SUBJECT_LIMIT - len(head) - 2  # two: the ": " after the type
    cut = rest[:room]
    if len(rest) > room and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return f"{head} {cut}".rstrip()


def rewrite_message(message: str) -> str:
    """The msg-filter body: rewrite only a non-compliant subject, else as-is.

    Used as ``git filter-branch --msg-filter`` so delivery-branch commits
    with a lowercase or over-long subject are normalized before push while
    every other line of the message is preserved exactly.
    """
    subject, sep, rest = message.partition("\n")
    if subject_is_compliant(subject):
        return message
    return normalize_subject(subject) + (f"{sep}{rest}" if sep else "")


def normalize_engine_subjects(workspace: str, git: Callable[..., str]) -> str:
    """Make the engine's own delivery commits pass committed; return new HEAD.

    ``git`` runs git in the workspace and raises EngineError on failure.
    Non-compliant subjects between main and HEAD are rewritten
    deterministically, preserving every change; already-compliant subjects
    are left untouched and churn no shas. The branch's HEAD is returned
    either way.
    """
    base_ref = "origin/main" if git("remote").strip() else "main"
    base_sha = git("rev-parse", base_ref).strip()
    subjects = git("log", "--format=%s", f"{base_sha}..HEAD").splitlines()
    if all(subject_is_compliant(subject) for subject in subjects):
        return git("rev-parse", "HEAD").strip()
    script = subject_filter_script()
    git_bin = shutil.which("git") or "git"
    msg_filter = f"{sys.executable} {script}"
    try:
        # A msg-filter that imports this module's own normalizer, so the
        # rewrite rule lives in exactly one place. filter-branch runs it in
        # the workspace, rewrites only messages, and preserves every tree.
        rewritten = sp.run(  # noqa: S603 - git with our own arguments
            [git_bin, "filter-branch", "-f", "--msg-filter", msg_filter, "--", f"{base_sha}..HEAD"],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            # Without this git prints a warning and sleeps 10 seconds (#1959).
            env={**os.environ, "FILTER_BRANCH_SQUELCH_WARNING": "1"},
        )
    finally:
        Path(script).unlink(missing_ok=True)
    if rewritten.returncode != 0:
        detail = rewritten.stderr.strip()[-200:]
        msg = f"could not normalize the engine's commit subjects: {detail}"
        raise EngineError(msg)
    return git("rev-parse", "HEAD").strip()


def subject_filter_script() -> str:
    """A temporary msg-filter script that runs this module's normalizer.

    filter-branch runs its msg-filter through a shell, so a ``-c "..."``
    program with embedded quotes does not survive that shell; a plain
    script path does. The script imports ``rewrite_message`` via the same
    interpreter (``sys.executable``), so the rule is not copied.
    """
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fetch:
        fetch.write(
            "import sys\n"
            "from dev_org.adapters.agents.acp.subjects import rewrite_message\n"
            "sys.stdout.write(rewrite_message(sys.stdin.read()))\n"
        )
    return fetch.name
