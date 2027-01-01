# ADR-DEV-033: The merge gate runs the whole test suite

How it is enforced: `src/dev_org/core/merge/steps/merge/tests/test_merge_gates.py` and `tests/test_ci_split.py`.

## Status

Accepted. Decided on 2026-12-15 (t-GH-838, part of epic #653).

## Context

The night watch merges green pull requests on its own (DEL-R21): a complete
PR with every check green on its newest commit is merged mechanically. Because
no person looks at a change before it lands, the check that admits it is the
only gate. That gate must therefore be sound against the whole codebase, and
soundness cannot come from guessing which tests a change touches.

The concrete scar: issue #647's failures came from
`src/dev_org/adapters/agents/tests/test_agent_adapter_contract.py`, a file a "tests the change seems to
touch" selection would have skipped. The change moved how a delivery attempt's
folders and checks are built; the failure surfaced in the engine contract that
shares that machinery. No diff-to-test map kept that file in scope, because the
relation was structural, not textual.

Speed still matters, because every pull request waits on the gate. The chosen
response is parallelism, not selection: the suite already runs its tests in
parallel, one worker per core of the runner (#653). The rules behind this
choice belong in the delivery specification and this record before the shuffled
parallel run lands, so the next worker finds the decision and why selection was
rejected.

## Options considered

- **Run only the tests a change seems to touch.** The watch merges green PRs
  on its own, so a skipped test is a regression that lands on `main`; on #647
  the failures came from a file any plausible selection would have skipped. A
  selective gate turns the admittance decision into a maintained, fallible map
  between diffs and tests. **Rejected.**
- **Buy larger GitHub runners for a faster full run.** Larger paid runners need
  a paid organization plan, which the owner does not want for a public
  repository. **Rejected.**
- **Host a self-hosted runner.** A self-hosted runner can execute arbitrary
  build steps under whatever permissions it holds, which is unsafe for a public
  repository that anyone may open a PR against. **Rejected.**
- **Split the suite across a wide or uncapped matrix.** GitHub's concurrency
  cap applies to the whole account, not one workflow; the loop already runs two
  delivery lanes, so a wide matrix would contend with real work (see #654).
  Splitting is still useful *bounded*, but the cap and the group counts live in
  the workflow, not the specification. **Rejected as uncapped; bounded sets
  stay a workflow detail.**

## Decision

The merge gate runs the whole test suite. A pull request is admitted only when
every test ran and passed; the gate never runs only the tests a change seems
to touch. Speed comes from running tests in parallel, never from choosing
tests. The tests themselves are written to make that safe: they are
independent of each other and of their order. These are `target` rules in
`spec/delivery.md` (DEL-R65, DEL-R66, extending DEL-R38) and in
`spec/generations.md` (GEN-R49, GEN-R50). Tool names, group counts and caps
never enter the specification; they live in the workflow.

## Consequences

- The admittance decision is a soundness decision first and a speed decision
  second: a change is verified against everything, and waiting is reduced by
  running in parallel, never by hoping a skipped test would have passed.
- The test suite must stay order-independent and side-effect-free for
  parallelism to be safe, which DEL-R15 and DEL-R38 already push toward; any
  test that only passes in one order is a defect, not a reason to pin the order.
- Every pull request waits for the full suite, so the run's speed is a joint
  concern of the suite and the workflow; a single slow test slows every merge.
- A person's hand no longer catches what the gate skipped: because the watch
  merges on its own, any weakness in test independence or selection is a
  regression on `main`, not a review comment.

## Related

- `spec/delivery.md` (DEL-R21 the merge gate, DEL-R38 the isolation rules it
  extends, DEL-R65 the whole-suite rule, DEL-R66 the parallelism rule),
  `spec/generations.md` (GEN-R49, GEN-R50).
- `.github/workflows/checks.yml` (the workflow that admits or refuses a change;
  #836 and #839 change it and the tests, not this record).
- issue #647 (the failure selection would have skipped), epic #653 (the
  decision lives here), issue #654 (the runner and matrix caps).
