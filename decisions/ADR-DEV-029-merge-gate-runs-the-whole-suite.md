# ADR-DEV-029: The merge gate runs the whole suite; speed comes from parallelism

## Status

Proposed. Implemented for the parallel, shuffled CI run and the same `dev-org
check` command (t-GH-653).

## Context

The suite takes 14 minutes locally (1946 tests, 11.12) and about 20 minutes
in CI. Every delivery runs it as verification, within a budget of 1800 seconds
(t-GH-633). Because the suite ran serially in a fixed order, two kinds of
coupling stayed hidden:

- **Shared resources outside the process**: the same file, port, database,
  tmux session or home folder. The loop deaths of 10–11.12 were this kind:
  tests wrote the live `loop-stop` (issues #642, #647). A parallel run shows
  them as collisions long before the night does.
- **Dependence on order**: a test that only passes because an earlier test
  left state behind, such as a module variable, `os.environ` or a cache. A
  shuffled order brings these out, reproducibly through the printed seed.

The pruning alternative was never safe here: the watch merges green pull
requests by itself, so the gate must stay the whole suite. On #647 the
failures came from `test_agent_adapter_contract.py`, a file that a
change-based selection would have skipped.

## Options considered

- **Run only the affected tests as the merge gate.** Cheapest, but the gate
  must judge everything the watch merges, and the watch merges on its own. A
  selection that skips `test_agent_adapter_contract.py` would have let #647's
  failure merge. Rejected: the gate admits changes to `main`, so it cannot
  prune tests.
- **Larger GitHub runners.** Faster, but a larger runner needs an
  organization on a paid plan. This repository is owned by a person on a free
  plan, so a bigger runner is not available. Rejected on cost and ownership.
- **A self-hosted runner.** A personal machine with these credentials would
  hold the repository's tokens and the operator's keys; for a *public*
  repository that is unsafe: anyone can open a pull request that runs code on
  the runner. Rejected on safety.
- **A matrix without a cap.** Splitting the suite across a matrix of jobs
  looks attractive, but the account-wide 20-job limit covers the loop's
  several lanes too (see issue #654), so an uncapped matrix would crowd out
  running deliveries. Rejected; the count check of #654 owns that budget after
  the suite is split.
- **Parallelism and shuffle in the already-owned free runner.** The runner is
  already free and already runs the suite; `pytest-xdist` (`-n auto`, one
  worker per core) shortens the wall-clock run, and the `pytest-randomly`
  dev dependency shuffles the order and prints the seed. Chosen.

## Decision

The check that admits a change to `main` runs the **whole** suite, and that
suite runs in **parallel and shuffled**. The parallel, shuffled form is one
command, shared by CI and the delivery gate:

- `pytest-xdist` and `pytest-randomly` are dev dependencies (`-n auto`, one
  worker per core; `pytest-randomly` shuffles and prints the seed it used).
- CI runs `dev-org check` with the parallel, shuffled suite, and the printed
  seed lets a failing order be replayed with `pytest --randomly-seed=<seed>`.
- `dev-org check` (the delivery verification a delivery runner invokes) runs
  the same parallel command, so its wall-clock time stays well inside the
  verify budget.

Every test that fails only in parallel or in shuffled order is fixed **at the
coupling** — its own tmp folder, port, environment, or a reset fixture — never
with a retry, a rerun plugin, or a pin of the order. The existing operator
guards (`the_operators_loop_is_left_alone`, `the_operators_log_is_left_alone`)
are proved to stay active inside each xdist worker process. Tool names, group
counts, targets and caps stay out of the specification; they live in the
workflow, so the spec stays stable as the split of #654 lands.

Speed comes from running the same work in fewer wall-clock seconds, not from
judging less. This is a decision about the *gate*, not a performance target:
no number in the spec promises a bound; the budget of t-GH-633 is the
delivery's own.

## Consequences

- The merge gate still judges every commit the watch could auto-merge, so a
  failure in a test file a change-based selection would skip cannot merge —
  the #647 class of miss is closed.
- Two years of hidden coupling are now visible: a test that only passes by
  order or by parallelism shows up as a red run with a replayable seed. Fixing
  those joins this delivery's scope.
- A test is now *allowed* to reach its own copy of anything mutable. The suite
  must allocate, not reuse; a test that reaches a shared absolute path fails
  the parallel run and must be fixed. This is a real cost on every new test:
  the discipline is the feature.
- The `dev-org check` command and the CI workflow must stay in lock-step:
  both are the same parallel, shuffled command. A drift between them (one
  parallel, one serial) would reintroduce exactly the hidden ordering the
  shuffle exists to expose. The two live in `check.py` and `checks.yml`, and
  the test that pins the command shape carries the coupling.
- A shuffled run is non-deterministic across runs until replayed. The seed is
  the replay key; losing it from a CI log would turn a red run into a
  non-deterministic hunt. The workflow keeps the seed line visible.

## Related

- `src/dev_org/commands/check.py` — the `_PARALLEL` pytest gate.
- `.github/workflows/checks.yml` — the `checks` job's parallel, shuffled run.
- `tests/conftest.py`, `tests/test_parallel_suite_guards.py` — the per-worker
  operator guards and their proof.
- `spec/delivery.md` — DEL-R38 extension and the count check of #654.
- t-GH-633 — the delivery verify budget, and #654 — the split and the
  matrix-job count check.
