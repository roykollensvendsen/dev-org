# ADR-DEV-022: Risk classes are decided from paths and labels

How it is enforced: `src/dev_org/core/merge/steps/merge/tests/test_risk.py`.

## Status

Accepted by implementation. Design for t-GH-262 (epic #198).

## Context

A delivery's risk class must be decided by something a machine can check,
because autonomous self-change (section 9.1) is allowed to act on low and
medium risk changes without a human decision, and must treat high risk ones
differently. The natural inputs are the two things the organization already
knows about a change before it is merged: the files the change touches and
the labels its issue carries. Identity, secrets, policy, migrations, CI, and
activation are the places where a mistake costs the most, so touching any of
them makes a change high risk.

Where the decision lives matters (ADR-DEV-011: placement follows
responsibility; ADR-DEV-012: the core depends on contracts, never concrete
adapters). The decision itself is deterministic policy, not board, Git, or
engine mechanics, so it belongs in the core; the effects (recording it on the
issue, in the PR, and on events) touch external systems and must stay behind
contracts the caller wires. Two further constraints shape the design:

- **A model may raise it but never lower it.** The implementing model states
  a view of the risk; that view must not be able to downgrade a change that
  the deterministic rules marked high. The recorded class is therefore the
  maximum of the decided class and the model's view, and the record only ever
  moves toward high.
- **No human gate.** The acceptance criteria call for a required independent
  review for high-risk changes once issue #34 exists. The independent-review
  mechanism does not exist yet, so the requirement is carried as data
  (`independent_review_required(..., gate=False)` is false) and no class
  waits on a human. The gate latches on when issue #34 is delivered.

## Options considered

1. **Put the classification in a board/Git adapter** (next to the concrete
   read of paths and labels). Rejected: the same policy must hold for an
   in-memory/local board and for a test; living in an adapter makes the rule
   reachable only by that system and inverts the dependency, exactly what
   ADR-DEV-011/012 forbid.
2. **Let the classifier also record effects (write the issue, the events,
   the PR body) directly.** Rejected: the core must own the decision and
   never the *how* of a specific board or Git front. Recording is wired by
   the caller against contracts.
3. **A deterministic classifier in the core with a versioned rules table; the
   PR body section produced by the runner; the issue/event recording supplied
   by the caller.** `RiskClassifier.classify(paths, labels)` applies a
   versioned rules table (paths and labels map to `low`/`medium`/`high`, with
   the high-risk places built in), `effective(decided, model)` enforces the
   raise-only monotonic rule, and the delivery runner adds a `## Risk` section
   (class plus rules version) to the PR body. Chosen: matches ADR-DEV-012,
   keeps the decision testable, and records the class somewhere it is already
   visible (the PR) while leaving the issue/event surfaces to the caller's
   contracts.

## Decision

Risk classification lives in `core/risk.py` as a pure, versioned policy
decision. `RiskClassifier.classify(paths, labels)` returns the highest class
any matched path or label rule carries (identity, secrets, policy, migrations,
CI, and activation are high risk; anything else is low); `effective` makes a
model's view raise but never lower the recorded class; and
`independent_review_required(cls, gate=False)` models the high-risk
independent-review requirement as data that is inactive until issue #34
supplies the mechanism — no human gate. The delivery runner records the class
in the PR body's `## Risk` section, naming the rules version so the class is
attributable. Recording the class on the issue and on events is the caller's
wiring against the existing `CiNotifier`-style contracts, not the core's.

## Amended: what changed in the file counts too (issue #2975)

Since rules version `1.1`, a high-risk path counts only when the change in it
is more than type annotations, imports, docstrings and comments. Roy asked for
this on 22 December, after PR #2968 waited for a person because of one file.

- `core/type_only.py` compares the two texts of a Python file as syntax trees.
  It knows no Git; the merge passes hand `core/pr_risk.py` the adapter that
  reads the texts.
- Anything uncertain stays high: a file that is not Python, one that cannot be
  read or parsed, and a new class or type alias.
- An import counts when the code uses its name, because the name may then run
  something else. So does one that hands a name on, through `__all__`,
  `import x as x` or `import *`. One that only types name does not count.
- A type counts when it can change what runs. That is one with a call in it,
  one that names `Annotated`, `ClassVar`, `Field`, `InitVar` or `KW_ONLY`, and
  every type in a class with a base other than `Protocol` or `object`. Such a
  base may read the types, as pydantic's does to check values.
- The accepted cost: a decorator can read a function's plain types, and an
  import nobody uses can still run code when it loads. Such a change alone does
  not wait for a person; the checks still judge it.
- The class and the first changed line that set it are told in the comment that
  asks for the review. A pull request's own text has no risk part (GIT-R13).

## Consequences

- Costs: the issue and event recording surfaces for the class are not
  implemented here; only the PR body section is. The decision and the
  monotonic rule are fully covered, and the same deterministic result is what
  those caller surfaces will record. Wiring them is a follow-up, not hidden in
  this change.
- Forecloses: nothing ADR-DEV-011/012 did not already establish; no new
  adapter is introduced. A model can no longer downgrade a high-risk change by
  stating a lower opinion of it.
- Gets worse: until issue #34 lands, a high-risk change does not trigger any
  review; that is the accepted trade to keep the no-human-gate property and is
  explicit in the acceptance criteria.
- The built-in rules are versioned (`1.1`), so a recorded class stays
  attributable to the table that produced it, and a caller may load its own
  versioned table.

## Related

t-GH-262 (this decision), epic #198, `core/change_frame.py` (the shared risk
classes and policy controller), ADR-DEV-011 (module placement), ADR-DEV-012
(core depends on contracts), ADR-DEV-021 (a sibling core policy decision and
the CI result event/comment contract), section 9.1 (bounded self-change and
risk classes).
