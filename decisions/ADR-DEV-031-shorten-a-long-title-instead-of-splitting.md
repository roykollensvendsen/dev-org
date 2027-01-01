# ADR-DEV-031: dev-org shortens an over-long title instead of splitting for it

How it is enforced: `src/dev_org/core/plan/slices/split/tests/test_split.py`.

## Status

Accepted by implementation. Design for t-GH-824. Extends the proposal step
of BOARD-R52 (ADR-DEV-029): of the three counts of BOARD-R5, one is mended,
not split.

## Context

The 13 December size check put `needs:split` on 54 open issues, and the loop
passed them over. 21 of them broke only the 60-character title count. A
person shortened those titles by hand on 14 December: a title over the limit
is not a decision the owner needs to make, and splitting an issue whose
criteria and expected files both fit is more machinery than the title asks
for.

BOARD-R38 says dev-org must never change a title, with four named
exceptions; shortening an over-long title would be a fifth. Nothing lets the
core do this today: `flag_split_needs` splits any large issue, and the
GitHub adapter's owned fields did not include the title.

## Options considered

- Keep splitting every over-long title. The owner still decides what is only
  a wording question, and the 54-issue backlog shows how often that is wrong.
- Shorten titles in the core with a rule-based truncation. A cut at 60
  characters drops words and meaning, and the acceptance criterion requires
  a title that keeps the meaning -- an engine's judgement, not a slice.
- Shorten through an engine seam, splitting only when the engine cannot. The
  engine reads the issue and names the meaning; the core keeps knowing only
  a callable (ADR-DEV-012), and a seam that is not wired changes nothing.

## Decision

When the title alone breaks the size check of BOARD-R5 -- the criteria and
the expected files both fit -- dev-org asks an engine seam
(`shorten_title`, a callable the caller wires to a session, the same shape
as `propose`) for a title of at most 60 characters. A usable answer (a non-
empty string, not the old title, within the limit) is written through the
board contract, the old title is kept word for word in a `devorg:renamed`
comment (the undo), and `needs:split` is never set. None, a too-long answer,
an unchanged answer, or an issue that breaks another count too leaves the
issue flagged exactly as before, with the reason. An issue the operator
marked with `needs:split` is never renamed: their label is a request for a
split, which dev-org respects.

## Consequences

- A title-only issue stays one pickable delivery instead of stopping for the
  owner, and the selector keeps it moving (the mandate).
- BOARD-R38 gains a fifth exception: dev-org may change a title it did not
  write in this one narrow case, always leaving the old words in a comment.
- The old title is recoverable for as long as the comment stands; deleting
  the comment loses the undo, the same durability trade the split note has
  (ADR-DEV-029).
- An engine must be wired by the composition edge before the loop shortens
  anything; until one is, the behaviour is unchanged. Whether the pass
  shortened or split is visible in the trace, never guessed.

## Related

- [ADR-DEV-029](ADR-DEV-029-propose-split-offered-once.md) (the proposal step this extends)
- The board surface's size check and its "never change a title" rule
  (BOARD-R5, BOARD-R38, BOARD-R52)