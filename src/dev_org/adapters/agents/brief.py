"""The rule on the faults a script can mend, carried in every engine's brief (issue #943).

On 15 December deliveries with sound code stopped on a commit subject of 77
characters and on a staged cache folder. dev-org now mends both itself, but
an engine told the limits up front rarely makes them. Two adapters (Claude
Code and the ACP engines) add :data:`MECHANICAL_FAULTS_RULE` to their brief.
"""

from __future__ import annotations

import pathlib
from typing import Final

from dev_org.model.results.cargo_results import is_rust_project

#: The longest commit subject the message table accepts (GIT-R3).
SUBJECT_LIMIT: Final = 72

#: Folders a tool writes while it runs; they are never part of a change.
NEVER_STAGED: Final = (".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__")

#: The check that refuses a source file growing past the main it started from (t-GH-1064).
RATCHET_TEST: Final = "tests/test_complexity_ratchet.py"

#: On 15 December a delivery for #909 passed its own tests but grew five files,
#: and the ratchet turned its work into a closed draft: the engine never knew.
GROWTH_RULE: Final = (
    "A source file may never pass 800 lines, and one already past 800 may not "
    "grow at all; no file may gain a switched-off lint limit (`noqa`). Put new "
    "code for a large file in a new small module that the old file only imports "
    f"and calls. Run `{RATCHET_TEST}` before you finish."
)

#: On 23 December PR #3206 (issue #3154) added a module to the agents folder
#: without a line in its guide, and only CI ran the guide test (issue #3210).
GUIDE_RULE: Final = (
    "A new Python file in a folder with an `AGENTS.md` gets its own line under "
    "that guide's \"What is here\" list; the folder's guide test fails without it."
)

#: The check that refuses a module whose upward imports, cycles or complex
#: functions rose from the main it started from (acceptance A87).
QUALITY_RATCHET_TEST: Final = "src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet.py"
#: The ratchet's own rule for a small SDP break on an old import (issue #5486).
QUALITY_SDP_TEST: Final = "src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet_sdp.py"
#: The ratchet's refusal of a rise in propagation cost (issue #5547).
QUALITY_COST_TEST: Final = "src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet_cost.py"

#: On 20 December PR #2104 (issue #2097) put a new module in the agents layer
#: that imported the core, and only CI ran the quality ratchet that refuses it.
LAYER_RULE: Final = (
    "A module may not import a module of a higher layer (the order is in "
    "`src/dev_org/core/observe/quality/quality/profile.py`; the agents may read core-common but "
    "never the rest of the core): put a rule the agents need in the core's "
    f"common part, or let the caller pass it in. Run `{QUALITY_RATCHET_TEST}`, "
    f"`{QUALITY_SDP_TEST}` and `{QUALITY_COST_TEST}` before you finish."
)

#: On 20 December PR #2117 (issue #1700) kept ruff green and still went red on
#: the quality ratchet: its new functions were over complexity 10 as the ratchet counts.
COMPLEXITY_RULE: Final = (
    "A module may not gain a function over complexity 10, and the quality ratchet counts "
    "stricter than ruff's C901: every `and` or `or`, every `assert`, every conditional "
    "expression and every comprehension adds one, so a function ruff passes can still be "
    "refused. Split such a function, in tests too, and let "
    f"`{QUALITY_RATCHET_TEST}` decide, not ruff."
)

#: On 16 December a delivery for issue #697 edited a source file with a shell
#: script whose text named the GitHub App key file; the credential guard refused it
#: twice and the delivery was lost (t-GH-1144).
EDITING_RULE: Final = (
    "Change files with your file-editing tool, not with shell scripts that embed "
    "file contents. A command the credential guard refuses must not be retried in "
    "another form to reach a credential; a second refusal ends the delivery."
)

#: On 16 December engines inherited the operator's Python environment, and uv
#: suggested ``--active``, which installs into the operator's (issue #1311).
PYTHON_ENV_RULE: Final = (
    "Run Python and its tools with `uv run` in the attempt folder, which uses that "
    "folder's own `.venv`; never `--active`, and never install into another environment."
)

#: Part of epic #3152 (issue #3172): a Rust project has no `uv`, and an engine
#: told to use it never runs cargo's own build, tests and lints before it reports.
CARGO_RULE: Final = (
    "This is a Rust project: run `cargo build`, `cargo test` and `cargo clippy` "
    "in the attempt folder before you report, and fix what they refuse."
)
CARGO_CACHE_RULE: Final = "Never stage cargo's build folder, `target`."


def _dev_org_only_rules() -> tuple[str, ...]:
    """The rules that name dev-org's own tests and folders (issue #3155).

    A Rust project has no ``src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet.py`` and no
    ``src/dev_org`` layer order, so its engine is never told to run them.
    """
    return (GROWTH_RULE, GUIDE_RULE, LAYER_RULE, COMPLEXITY_RULE)


def for_folder(directive: str, folder: str | None) -> str:
    """The directive told in the tools of the project in ``folder``.

    A Rust project, as :func:`is_rust_project` decides, gets :data:`CARGO_RULE`
    in place of the Python rule, cargo's build folder in place of the Python
    caches, and :data:`CARGO_EVIDENCE_RULE` in place of the pytest evidence,
    and loses the rules that name dev-org's own tests; any other folder keeps
    the directive word for word.
    """
    if folder is None or not is_rust_project(pathlib.Path(folder)):
        return directive
    brief = (
        directive.replace(PYTHON_ENV_RULE, CARGO_RULE)
        .replace(CACHE_RULE, CARGO_CACHE_RULE)
        .replace(EVIDENCE_RULE, CARGO_EVIDENCE_RULE)
    )
    for rule in _dev_org_only_rules():
        brief = brief.replace(rule + " ", "").replace(rule, "")
    return brief


#: On 16 December Claude Code ended its sessions after one step with most of the
#: budget left, and the issue became a draft (issue #1145).
SESSION_GOAL_RULE: Final = (
    "Start by writing a task list with your own task tool, one item per "
    "acceptance criterion. The whole issue is the goal of this session, not "
    "its first step: work in small logical steps towards every criterion."
)

#: On 15 December slice #956 lost its epic's "on Textual", and Claude Code built
#: the view by hand on raw terminal input (issue #1135). An issue's fixed
#: decisions now open the brief, above everything the engine may weigh.
DECIDED_HEADING: Final = "Decided, not open to change:"
DECIDED_RULE: Final = (
    "If you cannot keep one of these decisions, stop and say so in your report; "
    "never work around it or build something else in its place."
)


def _decision_lines(body: str) -> list[str]:
    """The lines under the issue's ``## Decisions`` heading.

    The agents layer may not import the core, so this reads the one heading
    the issue grammar names, the same way ``core.decisions_carried`` does.
    """
    lines: list[str] = []
    inside = False
    for raw in body.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if stripped.startswith("## "):
            inside = stripped == "## Decisions"
        elif inside and stripped:
            lines.append(stripped)
    return lines


def decided_first(mandate: str) -> str:
    """The mandate with its issue's decisions put first, or unchanged without any."""
    lines = _decision_lines(mandate)
    if not lines:
        return mandate
    return "\n".join([DECIDED_HEADING, *lines, DECIDED_RULE, "", mandate])


#: On 17 December issue #1243 was released after three attempts: the engine named
#: a file and a sentence as evidence, and each read as a missing test (issue #2504).
EVIDENCE_RULE: Final = (
    "Each acceptance criterion's evidence in the report is one test function, "
    "written `path::name`; never a file alone and never a sentence."
)

#: What a Rust project is told instead (issue #3205): dev-org reads the lines
#: ``cargo test`` prints, which name a test by its module path.
CARGO_EVIDENCE_RULE: Final = (
    "Prove each acceptance criterion with a test that `cargo test` runs. Its evidence "
    "in the report is that one test, named the way the `cargo test` lines print it, "
    "`module::test_name` (for example `tests::adds`); never a file alone and never a sentence."
)

#: The sentence a Rust project gets as :data:`CARGO_CACHE_RULE` instead.
CACHE_RULE: Final = (
    "Never stage a tool's cache folder: " + ", ".join(f"`{name}`" for name in NEVER_STAGED) + "."
)

MECHANICAL_FAULTS_RULE: Final = (
    f"Keep every commit subject, type included, at most {SUBJECT_LIMIT} "
    "characters long. "
    + CACHE_RULE
    + " "
    + GROWTH_RULE
    + " "
    + GUIDE_RULE
    + " "
    + LAYER_RULE
    + " "
    + COMPLEXITY_RULE
    + " "
    + EDITING_RULE
    + " "
    + PYTHON_ENV_RULE
    + " "
    + EVIDENCE_RULE
)
