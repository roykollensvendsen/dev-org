# ADR-DEV-025: CI splits the light docs job from the full code pipe

## Status

Accepted by implementation. Design for t-GH-554.

## Context

A docs-only pull request (for example #553, which changes only
`dev-org-specification.md`) runs the full checks pipe in CI: `uv sync
--all-extras`, ruff over the whole repository, mypy over `src`, and the
900-test pytest suite. Those steps exist for code; a markdown-only change
cannot break Python code, yet it pays for all of them and the strict base rule
holds a spec PR for a ~4-6 minute wait before it is CLEAN-mergeable. The
merge-friction post-mortem (#540) tracked this. The repository already has
fast, scoped document checks — `scripts/english.py` for messages and the
stdlib-only document tests in `tests/test_english_only.py`,
`tests/test_documentation.py`, `tests/test_acceptance_references.py` — but
they sit inside the heavy job and behind `uv sync`.

Branch protection on main requires the status contexts `commits` and
`checks (3.14)` (the latter is the run name of the `checks` matrix job on
Python 3.14). Any design must keep every PR CLEAN-mergeable, which means the
protected context must exist on every PR, including docs-only ones.

The risk classifier (ADR-DEV-022) reads changed paths to decide a delivery's
risk class. The CI split reads changed paths for a different purpose — what
must run to prove a change safe — so it is a separate decision, but it shares
the principle: decide from the change's own files, with a rule a machine can
check and a test can hold honest.

## Options considered

1. **GitHub's built-in `paths`/`paths-ignore` on two separate jobs.** Add a
   light `docs` job gated with `on.pull_request.paths: ['**.md','skills/**',
   'docs/**','decisions/**']` and gate the heavy `checks` job with
   `paths-ignore` of the same list. No third-party action. **Rejected:** the
   two filters are separate glob sets maintained in two places, so a path can
   match both or neither, and the mandate demands XOR ("every changed-path set
   maps to exactly one job, verified by a test"). A workflow-local assertion
   cannot see `on:` filters, so the guarantee would rest on prose, not proof.
   Worse, a skipped heavy job reports no status, so the protected
   `checks (3.14)` context would vanish on docs-only PRs and break CLEAN.
2. **Two jobs, light and heavy, both always present, branch protection updated
   to require both.** The `docs` job always runs cheaply and the heavy `checks`
   job always presents its context with heavy steps gated. **Rejected:** a
   required context must exist on every PR, so the heavy job can never be
   skipped; this adds a whole always-on second job that does near nothing on a
   code PR, and still needs branch-projection changes that CI itself cannot
   make reproducibly.
3. **One always-present `checks` job whose whole heavy torso is gated on a
   tested classification, with a light docs branch sharing the protected
   job.** The `changes` job decides **docs** or **code** with
   `scripts/classify_changes.py`, a single source of truth the regression
   tests in `tests/test_ci_change_classification.py` hold honest. The `checks`
   job always runs, so the protected `checks (3.14)` context always exists; on
   a docs-only change only the light branch (the English gate plus the
   document-structure checks, run under the plain interpreter with no `uv
   sync` and no pytest) runs, and on a code change the full pipe runs exactly
   as today. **Chosen:** keeps CLEAN without touching branch protection,
   gives the XOR a tested single source, and is the cheapest way to stop a
   docs PR paying for `uv sync`.

## Decision

CI decides a change's required work from the files it changes, using
`scripts/classify_changes.py` as the single source of truth: a path is
*docs* when it is a markdown page anywhere (`.md`) or lives under
`skills/`, `docs/` or `decisions/`; every other path is *code*. A change is
*docs-only* when every changed path is docs, and `code` is the fallback, so
classification is exclusive and exhaustive. The `changes` job runs the script;
a docs-only change runs the light docs branch of the always-present `checks`
job (`python scripts/check_docs.py <range>`, which reuses the stdlib document
tests and the English gate, no `uv sync`, no pytest, target well under a
minute); a code change runs the full pipe exactly as before. A push to main
always pays for the full pipe, so a docs change whose real gate was missed
cannot land on main unverified. Because the `checks` job always runs, the
required `checks (3.14)` context always exists and a docs-only PR stays
CLEAN-mergeable without any change to branch protection.

## Consequences

- Costs: the light docs job no longer runs `tests/test_documented_commands.py`
  (the console-output runner), because that test imports `dev_org.cli` and so
  needs the installed package and `uv sync`, which the light branch forbids;
  that test still runs in the full pipe on a code change and on every push to
  main. A docs-only PR therefore gets the English and document-structure
  gates but not the documented-invocation replay; the full pipe and the push
  to main are the backstop.
- Forecloses: the heavy job cannot be *skipped* for a docs-only change while
  the `checks (3.14)` context stays required; the light docs job lives inside
  the always-present `checks` job rather than as a separate named job. This is
  the price of keeping CLEAN without editing branch protection.
- Gets worse: the postgres service container on the `checks` job still starts
  even for a docs-only change (services are job-level, so they cannot be gated
  with the steps); a cold container pull can add tens of seconds, so the
  "well under a minute" target holds on warm runners, while the dominant win —
  dropping `uv sync`, ruff, mypy and the 900-test suite — holds everywhere.
- The XOR property is verified as data: `tests/test_ci_change_classification.py`
  exercises the four mandated regression cases (markdown-only, src, mixture,
  workflow) and classifies every currently tracked path exactly once, so a
  future path pattern that slips through both filters fails the suite.

## Related

t-GH-554 (this task), post-mortem #540, `scripts/classify_changes.py`,
`scripts/check_docs.py`, `.github/workflows/checks.yml`,
`tests/test_ci_change_classification.py`, ADR-DEV-022 (path-based risk
classes, a sibling decision from the same changed paths), AGENTS.md's
English-only and self-change rules.
