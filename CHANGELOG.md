# Changelog

Every release, what changed in it, and why. Dates are the tag's date. The
format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
versions follow [semantic versioning](https://semver.org/spec/v2.0.0.html).

## Unreleased

### Added

- The walking skeleton: the thinnest path through the whole system, end to
  end, green in CI on the first commit.
- The specification records the operator journey (attach and detach, reattach,
  restart recovery, zero-worker history, and the idle-versus-unavailable
  distinction; section 8.8) and defines the three independent insight
  capabilities (organizational history, authorized transcript access, and
  operator input) with acceptance evidence (section 8.9): a successful engine
  receipt proves admission, a distinct event or subsequent visible response
  proves consumption, and a read-only client cannot steer. Steering must not
  be activated in a shared organization before this acceptance condition is
  demonstrated. New acceptance tests A81-A83 (t-GH-171).
- The backlog pilot statement is aligned with the A81-A83 acceptance tests:
  the step-1 mandatory statement includes the three insight capabilities and
  a delivery that adds or removes an acceptance test must update the backlog
  pilot statement in the same PR (t-GH-217).
