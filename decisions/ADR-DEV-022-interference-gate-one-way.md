# ADR-DEV-022: The interference gate is one-way — ownership decides, declarations never block

## Status

Accepted. Decided by the project owner on 2026-12-08, as the fix for the
declarative deadlock observed 07.-08.12.2026 (post-mortem #540, fix #538).

## Context

The interference gate (issue #335) was implemented as a *mutual* check:
`overlap_partners` — used by `wait_reasons` / `ready_check` — listed every
peer whose declared "Expected files" overlapped the candidate's, without
asking whether that peer held anything. Two open issues declaring the same
file therefore blocked each other in a waiting circle, even when neither
had an open PR, a branch, or a running delivery.

On 07.-08.12 that circle froze the whole prio:1 speed chain: `ready-check
#527` reported seven overlapping-but-unclaimed peers (#510, #441, #420,
#419, #417, #376, #263), none of which moved, while the loop delivered
other work around them. All four Coffman conditions for deadlock held
(mutual exclusion on a file; hold-and-wait on declared files; no
preemption; circular wait), but the blocked resources were *declared*, not
physically held — hence "declarative deadlock": the gate predicted a
conflict that would never happen, then froze everyone because of it.

The gate has two layers, and the fix concerns only one:

- **The dynamic layer** (`running_files` in `BoardLoop`/`select`) — a live
  delivery's actual file sets. It already works one-way: only a running
  delivery blocks, and #491 releases the set when the delivery returns.
- **The static layer** (`overlap_partners` via `wait_reasons`/`ready_check`)
  — was mutual, and this ADR makes it one-way too.

## Options considered

- **Keep the gate mutual (status quo).** Rejected: it deadlocks the board
  whenever more than one open issue declares the same file, regardless of
  whether anyone actually works there. It also made readiness reports
  misleading ("overlaps #510, #441, …" names peers that hold nothing).
- **Remove the static layer entirely.** Rejected: `ready_check` and the
  operator's readiness view still need to name the *real* holder when one
  exists — "this file is claimed by an open PR on #51" is exactly the
  information an operator needs before starting a conflict.
- **Make the static layer one-way by claim (chosen).** A peer blocks only
  when it holds an actual claim on the shared files: an open PR on its
  branch (`has_open_pr`) or an existing branch (`has_branch`). A waiting
  peer with no claim holds nothing and never blocks.

## Decision

The interference gate is one-way by design: **ownership decides, and a
declaration alone never blocks.**

- `overlap_partners` returns a peer only when that peer has an open PR or a
  branch **and** its declared files overlap the candidate's. Implemented in
  #538; the dynamic `running_files` gate is unchanged.
- Consequence for fairness: the first candidate picked claims the shared
  file; the loser sees the winner's PR or branch on the next round and
  waits then. There is no risk of two deliveries touching one file: the
  winning delivery's branch/PR becomes the loser's blocking claim before
  the loser can start.
- A live delivery still blocks an overlapping candidate exactly as before
  (the dynamic gate); this ADR only removes the mutual static freeze.

## Consequences

- **Positive:** an issue whose files merely overlap waiting peers is
  eligible; prioritized chains move instead of freezing; readiness reports
  name real holders, not bystanders. Red/green tests pin the one-way rule
  (waiting peer does not block; PR/branch holder blocks both ways).
- **Risk:** a race — two candidates both see no claim and get picked in
  the same round. This is closed by the loop's single-take (one delivery
  per round) and by the dynamic gate: the first delivery's branch becomes
  the second's `has_branch` before the second can start.
- **Trade-off accepted:** an overlapping *waiting* candidate no longer
  appears in readiness reports until the actual holder appears. That is the
  intended simplification — reports describe reality (claims), not
  predictions.