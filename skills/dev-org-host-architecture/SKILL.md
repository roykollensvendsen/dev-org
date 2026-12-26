---
name: dev-org-host-architecture
description: Apply dev-org's architecture procedure in another project dev-org delivers in, without imposing dev-org's own ADRs, guards, or layer map. Use when a delivery runs in a host repository and its change crosses that project's boundaries.
last_reviewed: 2026-12-17 (split out of dev-org-architecture, issue #1461)
---

# Architecture in a host project

## In other projects dev-org works on

The three rules and the guards of [dev-org-architecture](../dev-org-architecture/SKILL.md) are **dev-org's own** architecture;
they do not travel. When dev-org delivers in a host repository, it must not
impose its own ADRs, guards, or layer map on that project. What does travel
is the *procedure*, and the delivery mandate carries it: every delivery in
every project now appends the architecture directive (core/delivery.py,
`architecture_directive`), so the engine asks these questions before it
builds:

1. **Which part of *this* project owns the decision?** The host's own
   structure decides. Read its AGENTS.md, CONTRIBUTING, and decisions/
   (or equivalent) before designing — `startup.py` already maps the host's
   documented components, contracts, and constraints; respect them.
2. **Does the project's center know only contracts, never adapters?** If the
   host's core reads an adapter's internals or imports a concrete adapter,
   that is a leak *in the host's terms* — flag it in the host's language, and
   let the host's own conventions dictate the fix.
3. **Is this a workaround for one specific engine or library?** Move it to
   the layer that owns that engine or library, and name the guard that
   catches it next time — a host test, if the host has tests.
4. **Is this a premature port?** A new abstraction with one user is a guess
   with a name, in any project.

And the ADR rule travels: a choice that would cost more to reverse than to
take is written down *before* building on it, in **the host's** decisions
directory and in the host's format — never in dev-org's decisions/.

What does not travel: dev-org's ADR-DEV-011/012, its layer map, and its
`tests/test_architecture.py`. Those are mechanisms for *this* repository.
If a host wants the same assurance, the host builds its own guard from its
own boundaries; offer that, do not copy it in.

The boundary is deliberately the mandate: the core's directive is short and
general, so it guides without overriding the host's own conventions. The
host's AGENTS.md always outranks dev-org's directive when they conflict.

## Cutting a costly import

The [decoupling recipe](../dev-org-decouple/SKILL.md) works in a host project
too. Measuring, cuts (a) and (b), one edge per pull request, and
move-then-repoint hold in any language `dev-org quality` measures; cut (c)
needs that language's form of an interface.
