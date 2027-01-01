"""The guides a learning session is shown, and the branch and words its lesson is proposed with (issue #5798).

Everything happens in a scratch copy of main's newest commit, so neither the
shared checkout nor a delivery's workspace is touched. The rules for what a
lesson may change are in ``dev_org.core.plan.modules.module_learning``.
"""

from __future__ import annotations

import contextlib
import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms
from dev_org.foundation.support.git_run import run_git
from dev_org.model.results.delivery_identity import delivery_identity

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from pathlib import Path

    from dev_org.core.plan.modules.hard_won import DeliveredMerge
    from dev_org.core.plan.modules.module_learning import Lesson

#: Where the guides a lesson may change live, as patterns from the repository's root.
_GUIDES = ("skills/*/SKILL.md", "experts/*.md", "src/**/AGENTS.md")

#: How a module's agent file names a skill it loads.
_SKILL_LINK = re.compile(r"skills/[a-z0-9-]+/SKILL\.md")

#: The trailers of a commit no delivery made; the session does not say its model or its identity (GIT-R7).
_TRAILERS = "Engine: claude-code\nModel: unknown\nSession: unknown"


#: What every lesson's pull request is for, in words for somebody new to the project.
_INTENT = (
    "A change that was hard to finish has taught something the written guides do not say yet. "
    "This adds it to one guide, so the next agent that works there does not learn it again."
)


#: What the learning step itself held the lesson against before it opened.
_CHECKED = (
    "Before it opened, the lesson was held to the limits on its size and its sentences, "
    "and compared with the other guides so it repeats none of them."
)


def _git(folder: Path, *args: str) -> None:
    """One git command that must work."""
    code, _ = run_git(folder, args)
    if code != 0:
        msg = f"git {args[0]} failed with exit code {code}"
        raise RuntimeError(msg)


@contextlib.contextmanager
def main_copy(checkout: Path, pr: str) -> Iterator[Path]:
    """A scratch copy of main's newest commit, removed when the block ends."""
    copy = forms.diagnosis_work_dir() / f"learning-{pr}"
    copy.parent.mkdir(parents=True, exist_ok=True)
    run_git(checkout, ["worktree", "remove", "--force", str(copy)])  # one a killed loop left behind
    _git(checkout, "fetch", "--quiet", "origin", "main")
    _git(checkout, "worktree", "add", "--quiet", "--detach", str(copy), "origin/main")
    try:
        yield copy
    finally:
        run_git(checkout, ["worktree", "remove", "--force", str(copy)])


def guides_in(copy: Path) -> dict[str, str]:
    """Every skill, domain expert and module agent file, with its text."""
    found = sorted(path for pattern in _GUIDES for path in copy.glob(pattern))
    return {path.relative_to(copy).as_posix(): path.read_text(encoding="utf-8") for path in found}


def _nearest(path: str, guides: dict[str, str]) -> str:
    """The agent file of the innermost module that holds ``path``, or empty."""
    folders = PurePosixPath(path).parents
    return next((name for folder in folders if (name := f"{folder}/AGENTS.md") in guides), "")


def guides_of(changed: Iterable[str], guides: dict[str, str]) -> dict[str, str]:
    """The agent files of the modules a delivery changed, and the skills those files load."""
    modules = sorted({_nearest(path, guides) for path in changed} - {""})
    skills = sorted({name for module in modules for name in _SKILL_LINK.findall(guides[module])})
    return {name: guides[name] for name in [*modules, *skills] if name in guides}


def branch_for(merge: DeliveredMerge) -> str:
    """The lesson's branch: dev-org's own, and like a diagnosis's no delivery branch of the closed issue."""
    return f"devorg/learning-{merge.pr}"


def title_for(merge: DeliveredMerge) -> str:
    """The subject of the lesson's one commit, and the title of its pull request."""
    return f"docs: Keep what PR #{merge.pr} taught for the next agent"


def push_lesson(copy: Path, merge: DeliveredMerge, lesson: Lesson) -> None:
    """Write the lesson into its guide, commit it as dev-org and push its branch."""
    guide = copy / lesson.path
    guide.parent.mkdir(parents=True, exist_ok=True)
    guide.write_text(lesson.text.rstrip("\n") + "\n", encoding="utf-8")
    message = (
        f"{title_for(merge)}\n\n"
        "A delivery that met trouble on its way knows something the guides do not.\n"
        "Until now that was lost when its session ended. This writes it down.\n\n"
        f"Issue: #{merge.issue}\n{_TRAILERS}\n"
    )
    name, email = delivery_identity()
    _git(copy, "add", "--", lesson.path)
    _git(copy, "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "--quiet", "-m", message)
    _git(copy, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch_for(merge)}")


def body_for(merge: DeliveredMerge, lesson: Lesson, reasons: Sequence[str]) -> str:
    """The pull request's text, in the layout every pull request here follows (GIT-R13)."""
    return "\n".join(
        [
            "## Intent",
            "",
            _INTENT,
            "",
            "## What changed",
            "",
            f"One guide, `{lesson.path}`, says what the delivery in PR #{merge.pr} taught.",
            "",
            "## What a reviewer should push on",
            "",
            "Whether the lesson is true in general, or only in the one delivery it comes from.",
            "",
            "## How it was checked",
            "",
            _CHECKED,
            "",
            "## The details, for whoever maintains this",
            "",
            f"PR #{merge.pr} delivered issue #{merge.issue}, and was asked for its lesson because:",
            "",
            *[f"- {reason}" for reason in reasons],
            "",
            "- Made by: claude-code, unknown, session unknown",
            "",
            f"No issue: a lesson from a merged delivery, PR #{merge.pr}.",
            "",
        ]
    )


__all__ = ["body_for", "branch_for", "guides_in", "guides_of", "main_copy", "push_lesson", "title_for"]
