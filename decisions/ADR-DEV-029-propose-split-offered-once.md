# ADR-DEV-029: dev-org offers a split itself, once, never again after the operator keeps it whole

How it is enforced: `src/dev_org/core/plan/slices/split/tests/test_split_proposal.py`.

## Status

Accepted by implementation. Design for t-GH-755 (epic #198). Implements the
proposal step of BOARD-R49 and BOARD-R52: dev-org both answers the
operator's `needs:split` and, when an open delivery is too large, asks for a
split on its own.

## Context

BOARD-R49 says the operator may ask for a split before any attempt by adding
`needs:split`; dev-org then has a session write the proposal as a `split`
note and starts no delivery of the issue. The carry-out (`dev-org approve`)
already exists (BOARD-R30) and the time-out reaction exists
(`post_timeout_split_note`, BOARD-E8). What is missing is the proposal step
itself and the proactive flag: dev-org never writes the proposal note, and
it never decides that an issue is too large for one delivery. The operator
had to ask an outside session to split #646 by hand on 13 December.

Two of the three counts of BOARD-R5 (more than three criteria, more than
eight expected files, a title over 60 characters) mark an issue that will
probably run out of time in one delivery. BOARD-R5 already calls such an
issue "a large slice" that may still be picked; this change stops it being
picked when no one has marked it, by asking for a split instead.

## Decision

- The core gains an idempotent proposal step, `split.propose_a_split`: given
  an issue and a proposal producer (`propose`, a callable the caller wires to
  a session — a stand-in in a test), it writes at most one `split` note
  carrying the BOARD-E16 proposal, adding `needs:split` in the same step.
  The core knows only the `CommentBoard` contract and the proposal producer,
  never a concrete engine (ADR-DEV-012).
- dev-org flags an issue itself only when everything below holds, checked in
  this order: it is a delivery, not an epic; it does not already carry
  `needs:split`; no delivery is in flight on it (no open PR, no branch); and
  dev-org has not already written a split note on it. When all hold and the
  issue breaks a count of BOARD-R5, dev-org adds `needs:split` once and, when
  a producer is wired, writes the proposal note.
- The durable memory that a split was already offered is the `devorg:split`
  note itself. Because `needs:split` and the note are written together and
  the note is never deleted, the operator taking the label off (keeping the
  issue whole) still leaves the note, so dev-org does not offer a split
  again. The same rule answers an operator-set `needs:split`: when the note
  already exists, dev-org writes nothing more.
- The loop carries the step through a best-effort anonymous callable
  (`propose_splits`), the same shape as the merge pass and the blockage
  check, so the core never names an adapter.

It is out of scope to carry a split out without the operator's yes
(OD-BOARD-10): `dev-org approve` stays the only way a proposal becomes
slices. Building the proposal that meets BOARD-R29 — the session's judgement
of which criteria belong together — is the producer's job, not this core's;
that is why the producer is a parameter.

## Consequences

- An issue too large for one delivery is no longer picked until the operator
  either approves a proposed split or takes `needs:split` off, so it cannot
  time out repeatedly (this change's mandate).
- The operator keeps the final say, and undoing is one action: take the
  label off. dev-org then respects it for as long as the note stands.
- A real proposal producer must be wired by the composition edge (the CLI);
  until one is, dev-org flags large issues and stops them from starting, and
  writes the note only when a producer is supplied. Whether the flagging
  pass writes a note is thus visible in the trace, never guessed.