# ADR-DEV-034: Deliveries run a pinned known-good dev-org

How it is enforced: `src/dev_org/service/settings/tests/test_delivery_pin.py`.

## Status

Accepted. Decided on 2026-12-15 (t-GH-852).

## Context

dev-org delivers its own code, and the rig that runs the delivery loop is
fast-forwarded to `origin/main` every round (`advance_rig`, t-GH-657). So a
change merged to `main` becomes the code every delivery runs, including the
one that would repair a change that broke the deliveries themselves. On 14
December a rule about pull request text, merged the day before, refused every
draft for a day, and the loop could not deliver its own repair because it was
itself running the newest `main`.

The demand is that a change to how dev-org delivers must prove itself on one
delivery before every delivery depends on it. The rig should run a pinned,
known-good version of dev-org, and adopt a newer version only after one trial
delivery on it has opened a pull request whose checks pass. Pinning the engine
or the model is out of scope: only dev-org's own code is pinned.

## Options considered

- **Do nothing: keep letting the rig run the newest `main`.** A merged change
  that breaks a delivery stops every delivery with no guard, exactly the 14
  December failure. **Rejected.**
- **A gate in CI that blocks a delivery-breaking change.** The failures of 14
  December were prescriptive rule changes that CI could not predict; a delivery
  that refuses to start is hard to catch in ordinary CI because CI does not run
  the delivery loop. **Rejected.**
- **Pin the rig to a commit and require a human to move it.** A human in the
  loop slows adoption of every good merge and there may be no human at night.
  **Rejected.**
- **Pin the rig and let the night watch run one trial delivery, moving the
  pin only when the trial's pull request is green.** The trial is mechanical
  and bounded: one delivery on the new version, and the pin moves only on a
  verified green pull request. A failed trial keeps the old known-good code
  and is retried only at the next change to `main`, so the same broken version
  is never burned through again. **Chosen.**

## Decision

dev-org runs a pinned commit of its own code, recorded in the operator's
settings folder as its own small `pin` file (a bare commit SHA, one line) beside
the other settings. A separate one-line file makes the pin safe to write
atomically and lets the night watch read and write it from bash as easily as the
loop reads it from Python, never risking a torn `config.toml`. The night watch
fast-forwards the rig to that pinned commit, never to the newest `main` on its
own. When `main` moves past
the pin, the watch runs one trial delivery on the new commit; only when that
delivery opens a pull request whose checks pass does it write the new commit
as the pin and advance the rig. A failed trial keeps the old pin, writes why
to the trace, and is retried only when `main` changes again — never looping on
the same commit.

## Consequences

- A merged change reaches a live delivery only through a green trial delivery,
  so a delivery-breaking change no longer removes the loop's ability to fix
  itself.
- Delivery adoption of a good `main` is delayed by at least one delivery
  round, the cost of proof.
- The trial delivery is real engine work and can fail for reasons unrelated to
  the new code (a flaky check, a temporary board state), so a trial failure is
  recorded but the pin is simply kept; the next change to `main` is the next
  chance to prove.
- The pin is a second source of "which dev-org is the rig running", beside the
  checkout itself; drift between them (a pin that no longer exists on `main`)
  is a state error the watch names and leaves for the operator.

## Related

- `scripts/night-watch.sh` (`advance_rig` fast-forwards the rig), the topic
  of t-GH-657 and t-GH-589.
- `src/dev_org/service/loop/service.py` (the loop, the delivery runner, the merge gate).
- The 14 December pull request text rule failure this guards against.
